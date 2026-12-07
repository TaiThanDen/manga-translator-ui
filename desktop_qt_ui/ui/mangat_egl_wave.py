"""Present the original Libraries.dev renderer on a Linux EGL surface.

The bundled JavaScript computes the wave and emits the GLES commands from
WaveRenderer. Qt paints its premultiplied output over the Reader artwork.
"""

from concurrent.futures import ThreadPoolExecutor
from ctypes import CDLL, POINTER, byref, c_char_p, c_float, c_int, c_ssize_t, c_ubyte, c_uint, c_void_p, create_string_buffer
from functools import cache
from pathlib import Path
import sys
from time import monotonic

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QImage
from PyQt6.QtQml import QJSEngine, QJSValue


U, I, F, P = c_uint, c_int, c_float, c_void_p
EGL_NONE = 0x3038
RGBA, UNSIGNED_BYTE = 0x1908, 0x1401
MAX_RENDER_EDGE = 600
SCRIPT = Path(__file__).with_name("libraries_dev") / "dist" / "egl-wave.js"


class WaveUnavailable(RuntimeError):
    pass


def bind(lib, name, result, *types):
    function = getattr(lib, name)
    function.restype = result
    function.argtypes = types
    return function


class EglSurface:
    """Private surfaceless EGL context, independent of Qt's compositor."""

    def __init__(self, width, height):
        self.egl = CDLL("libEGL.so.1")
        self.gl = CDLL("libGLESv2.so.2")
        self.display = self.surface = self.context = None
        self.initialized = False
        self.make_current = bind(self.egl, "eglMakeCurrent", U, P, P, P, P)
        try:
            self.open(width, height)
        except Exception:
            self.close()
            raise

    def open(self, width, height):
        def egl(name, result, *types):
            return bind(self.egl, "egl" + name, result, *types)

        # EGL_PLATFORM_SURFACELESS_MESA and EGL_OPENGL_ES_API.
        self.display = egl("GetPlatformDisplay", P, U, P, P)(0x31DD, None, None)
        init = egl("Initialize", U, P, POINTER(I), POINTER(I))
        if not self.display or not init(self.display, None, None):
            raise WaveUnavailable("EGL surfaceless initialization failed")
        self.initialized = True
        if not egl("BindAPI", U, U)(0x30A0):
            raise WaveUnavailable("EGL cannot bind OpenGL ES")
        # Pbuffer, ES 3, RGBA8.
        values = (I * 13)(0x3033, 1, 0x3040, 0x40, 0x3024, 8, 0x3023, 8,
                          0x3022, 8, 0x3021, 8, EGL_NONE)
        config, count = P(), I()
        choose = egl("ChooseConfig", U, P, POINTER(I), POINTER(P), I, POINTER(I))
        if not choose(self.display, values, byref(config), 1, byref(count)) or not count.value:
            raise WaveUnavailable("No EGL configuration supports OpenGL ES 3")
        surface = egl("CreatePbufferSurface", P, P, P, POINTER(I))
        context = egl("CreateContext", P, P, P, P, POINTER(I))
        self.surface = surface(self.display, config, (I * 5)(0x3057, width, 0x3056, height, EGL_NONE))
        self.context = context(self.display, config, None, (I * 3)(0x3098, 3, EGL_NONE))
        if not self.surface or not self.context:
            raise WaveUnavailable("EGL could not create the wave surface")

    def begin(self):
        if not self.make_current(self.display, self.surface, self.surface, self.context):
            raise WaveUnavailable("EGL could not activate the wave surface")

    def end(self):
        self.make_current(self.display, None, None, None)

    def close(self):
        if self.initialized:
            if self.context:
                bind(self.egl, "eglDestroyContext", U, P, P)(self.display, self.context)
            if self.surface:
                bind(self.egl, "eglDestroySurface", U, P, P)(self.display, self.surface)
            bind(self.egl, "eglTerminate", U, P)(self.display)
            self.initialized = False


# The upstream renderer only uses this fixed subset of WebGL2. Each tuple
# specifies a GLES signature and argument positions containing object handles.
DRAW_CALLS = {
    "activeTexture": ((U,), ()),
    "attachShader": ((U, U), (0, 1)),
    "bindAttribLocation": ((U, U, c_char_p), (0,)),
    "bindBuffer": ((U, U), (1,)),
    "bindFramebuffer": ((U, U), (1,)),
    "bindTexture": ((U, U), (1,)),
    "blendFunc": ((U, U), ()),
    "clear": ((U,), ()),
    "clearColor": ((F, F, F, F), ()),
    "deleteProgram": ((U,), (0,)),
    "disable": ((U,), ()),
    "drawArrays": ((U, I, I), ()),
    "enable": ((U,), ()),
    "enableVertexAttribArray": ((U,), ()),
    "framebufferTexture2D": ((U, U, U, U, I), (3,)),
    "generateMipmap": ((U,), ()),
    "scissor": ((I, I, I, I), ()),
    "texParameteri": ((U, U, I), ()),
    "uniform1f": ((I, F), (0,)),
    "uniform1i": ((I, I), (0,)),
    "uniform2f": ((I, F, F), (0,)),
    "useProgram": ((U,), (0,)),
    "vertexAttribPointer": ((U, I, U, c_ubyte, I, P), ()),
    "viewport": ((I, I, I, I), ()),
}


class GlesCommands:
    def __init__(self, gl, image):
        self.gl = gl
        self.handles = {None: 0}
        self.image_size = image.width(), image.height()
        self.source = image.constBits().asstring(image.sizeInBytes())
        self.calls = {}
        for name, (types, handles) in DRAW_CALLS.items():
            self.calls[name] = self.bind_draw(name, types, handles)
        for kind, plural in (("Buffer", "Buffers"), ("Texture", "Textures"), ("Framebuffer", "Framebuffers")):
            generate = self.function("Gen" + plural, None, I, POINTER(U))
            delete = self.function("Delete" + plural, None, I, POINTER(U))
            self.calls["create" + kind] = self.generate_one(generate)
            self.calls["delete" + kind] = self.delete_one(delete)
        self.calls.update({
            "createProgram": self.create_program,
            "createShader": self.create_shader,
            "shaderSource": self.shader_source,
            "compileShader": self.check_shader,
            "linkProgram": self.check_program,
            "getUniformLocation": self.uniform_location,
            "texImage2D": self.upload_texture,
            "bufferData": self.buffer_data,
            "bufferSubData": self.buffer_sub_data,
            "uniform1fv": self.uniform_array("Uniform1fv", 1),
            "uniform3fv": self.uniform_array("Uniform3fv", 3),
        })

    def function(self, name, result, *types):
        return bind(self.gl, "gl" + name, result, *types)

    def bind_draw(self, name, types, handles):
        function = self.function(name[0].upper() + name[1:], None, *types)

        def call(*values):
            args = []
            for position, (kind, value) in enumerate(zip(types, values)):
                if position in handles:
                    value = self.handles[value]
                if kind is c_char_p:
                    value = value.encode()
                elif kind is not F:
                    value = int(value)
                args.append(value)
            function(*args)

        return call

    def generate_one(self, generate):
        def call(handle):
            actual = U()
            generate(1, byref(actual))
            self.handles[handle] = actual.value
        return call

    def delete_one(self, delete):
        def call(handle):
            actual = U(self.handles.pop(handle))
            delete(1, byref(actual))
        return call

    def create_program(self, handle):
        self.handles[handle] = self.function("CreateProgram", U)()

    def create_shader(self, handle, shader_type):
        self.handles[handle] = self.function("CreateShader", U, U)(int(shader_type))

    def shader_source(self, handle, source):
        strings = (c_char_p * 1)(source.encode())
        self.function("ShaderSource", None, U, I, POINTER(c_char_p), P)(self.handles[handle], 1, strings, None)

    def check_shader(self, handle):
        self.validate("Shader", "CompileShader", 0x8B81, handle)

    def check_program(self, handle):
        self.validate("Program", "LinkProgram", 0x8B82, handle)

    def validate(self, kind, command, status, handle):
        actual = self.handles[handle]
        self.function(command, None, U)(actual)
        result = I()
        get = self.function("Get" + kind + "iv", None, U, U, POINTER(I))
        get(actual, status, byref(result))
        if not result.value:
            message = create_string_buffer(2048)
            self.function("Get" + kind + "InfoLog", None, U, I, P, P)(actual, len(message), None, message)
            raise WaveUnavailable(message.value.decode(errors="replace"))

    def uniform_location(self, handle, program, name):
        find = self.function("GetUniformLocation", I, U, c_char_p)
        self.handles[handle] = find(self.handles[program], name.encode())

    def upload_texture(self, *args):
        upload = self.function("TexImage2D", None, U, I, I, I, I, I, U, U, P)
        if not args:
            width, height = self.image_size
            upload(0x0DE1, 0, RGBA, width, height, 0, RGBA, UNSIGNED_BYTE, self.source)
        else:
            *numbers, pixels = args
            upload(*map(int, numbers), bytes(map(int, pixels)) if pixels is not None else None)

    def buffer_data(self, target, values, usage):
        if isinstance(values, list):
            buffer = (F * len(values))(*values)
            size = len(values) * 4
        else:
            size, buffer = int(values), None
        self.function("BufferData", None, U, c_ssize_t, P, U)(int(target), size, buffer, int(usage))

    def buffer_sub_data(self, target, offset, values):
        buffer = (F * len(values))(*values)
        self.function("BufferSubData", None, U, c_ssize_t, c_ssize_t, P)(
            int(target), int(offset), len(values) * 4, buffer,
        )

    def uniform_array(self, name, width):
        function = self.function(name, None, I, I, POINTER(F))

        def call(handle, values):
            buffer = (F * len(values))(*values)
            function(self.handles[handle], len(values) // width, buffer)
        return call

    def replay(self, commands):
        for name, *values in commands:
            try:
                call = self.calls[name]
            except KeyError as error:
                raise WaveUnavailable(f"Unsupported renderer command {name}") from error
            call(*values)


class EglRenderer:
    def __init__(self, artwork, width, height):
        self.raster_width, self.raster_height = artwork.width(), artwork.height()
        self.engine = QJSEngine()
        result = self.engine.evaluate(SCRIPT.read_text(encoding="utf-8"), str(SCRIPT))
        self.check_js(result)
        exports = self.engine.globalObject().property("DistortionWaveEgl")
        self.draw = exports.property("drawWave")
        start = exports.property("startWave")
        initial = start.call([QJSValue(value) for value in
                              (width, height, self.raster_width, self.raster_height)])
        self.check_js(initial)
        self.duration = initial.property("duration").toNumber()
        self.pixels = create_string_buffer(self.raster_width * self.raster_height * 4)
        self.surface = EglSurface(self.raster_width, self.raster_height)
        try:
            self.commands = GlesCommands(self.surface.gl, artwork)
            self.read = self.commands.function("ReadPixels", None, I, I, I, I, U, U, P)
            self.surface.begin()
            try:
                self.commands.replay(initial.property("commands").toVariant())
            finally:
                self.surface.end()
        except Exception:
            self.close()
            raise

    @staticmethod
    def check_js(result):
        if result.isError():
            raise WaveUnavailable(result.toString())

    def frame(self, elapsed):
        output = self.draw.call([QJSValue(elapsed)])
        self.check_js(output)
        self.surface.begin()
        try:
            self.commands.replay(output.property("commands").toVariant())
            self.read(0, 0, self.raster_width, self.raster_height, RGBA, UNSIGNED_BYTE, self.pixels)
        finally:
            self.surface.end()
        image = QImage(self.pixels.raw, self.raster_width, self.raster_height, self.raster_width * 4,
                       QImage.Format.Format_RGBA8888_Premultiplied)
        return image.mirrored(False, True), output.property("cleared").toBool()

    def close(self):
        self.surface.close()
        self.draw = None
        self.engine = None


@cache
def wave_worker():
    return ThreadPoolExecutor(max_workers=1, thread_name_prefix="mangat-wave")


def ready_renderer(image, width, height):
    renderer = EglRenderer(image, width, height)
    try:
        # Mesa defers shader compilation until its first real draw. Warm it
        # here so the animation starts on time and Qt stays responsive.
        renderer.frame(0.65)
    except Exception:
        renderer.close()
        raise
    return renderer


class EglWave:
    @staticmethod
    def available():
        return sys.platform.startswith("linux") and SCRIPT.is_file()

    def __init__(self, key, effect):
        self.key = key
        self.started = None
        self.cleared = False
        self.image = QImage()
        self.renderer = None
        self.future = None
        self.opening = None
        self.completed = False
        size = effect.bounds.size()
        if max(size.width(), size.height()) > MAX_RENDER_EDGE:
            size.scale(QSize(MAX_RENDER_EDGE, MAX_RENDER_EDGE), Qt.AspectRatioMode.KeepAspectRatio)
        size = QSize(max(1, size.width()), max(1, size.height()))
        image = effect.pixmap.copy(effect.source).toImage().scaled(
            size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation,
        ).convertToFormat(QImage.Format.Format_RGBA8888)
        self.opening = wave_worker().submit(ready_renderer, image, effect.bounds.width(), effect.bounds.height())

    def tick(self, now):
        if self.opening is not None and self.opening.done():
            self.renderer = self.opening.result()
            self.opening = None
            self.started = now
        if self.renderer is None:
            return
        elapsed = now - self.started
        if elapsed >= self.renderer.duration:
            self.completed = True
            return
        if self.future is not None and self.future.done():
            self.image, self.cleared = self.future.result()
            self.future = None
        if self.future is None:
            self.future = wave_worker().submit(self.renderer.frame, elapsed)

    def close(self):
        renderer, opening = self.renderer, self.opening
        if renderer is not None:
            wave_worker().submit(renderer.close)
        elif opening is not None and not opening.cancel():
            def dispose():
                error = opening.exception()
                if error is None:
                    opening.result().close()
            wave_worker().submit(dispose)
        self.renderer = self.opening = self.future = None
