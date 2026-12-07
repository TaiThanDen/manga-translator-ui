var DistortionWaveEgl=(()=>{var j=Object.defineProperty,_e=Object.defineProperties,Le=Object.getOwnPropertyDescriptor,De=Object.getOwnPropertyDescriptors,Ue=Object.getOwnPropertyNames,de=Object.getOwnPropertySymbols;var xe=Object.prototype.hasOwnProperty,Ce=Object.prototype.propertyIsEnumerable;var pe=(a,e,t)=>e in a?j(a,e,{enumerable:!0,configurable:!0,writable:!0,value:t}):a[e]=t,Z=(a,e)=>{for(var t in e||(e={}))xe.call(e,t)&&pe(a,t,e[t]);if(de)for(var t of de(e))Ce.call(e,t)&&pe(a,t,e[t]);return a},ve=(a,e)=>_e(a,De(e));var Be=(a,e)=>{for(var t in e)j(a,t,{get:e[t],enumerable:!0})},Ie=(a,e,t,o)=>{if(e&&typeof e=="object"||typeof e=="function")for(let r of Ue(e))!xe.call(a,r)&&r!==t&&j(a,r,{get:()=>e[r],enumerable:!(o=Le(e,r))||o.enumerable});return a};var ze=a=>Ie(j({},"__esModule",{value:!0}),a);var nt={};Be(nt,{drawWave:()=>ot,startWave:()=>it});Object.fromEntries||(Object.fromEntries=a=>{let e={};for(let[t,o]of a)Object.defineProperty(e,t,{value:o,enumerable:!0,configurable:!0,writable:!0});return e});var ge={colorful:{colors:[[255,201,21],[126,196,255],[180,40,230],[235,100,160],[255,176,122],[154,160,255],[127,217,238]],ahead:[255,122,182],behind:[90,190,255]},green:{colors:[[53,186,0],[140,235,90],[0,196,110],[190,250,130],[40,160,60],[110,225,160],[90,210,40]],ahead:[196,255,120],behind:[0,150,70]},ocean:{colors:[[40,120,255],[90,200,255],[20,80,200],[120,230,240],[60,150,255],[150,180,255],[0,180,220]],ahead:[150,230,255],behind:[30,70,220]},sunset:{colors:[[255,140,60],[255,90,120],[255,200,80],[240,70,90],[255,170,120],[220,90,200],[255,120,80]],ahead:[255,220,120],behind:[200,60,160]},mono:{colors:[[240,240,245],[200,205,215],[255,255,255],[170,175,190],[225,228,235],[190,195,205],[245,245,250]],ahead:[255,255,255],behind:[160,165,180]}};function Te(a){let e={type:a,anticipation:.5,travel:2.28,launchGap:0,linger:-.35,rimFade:3.03,returnSpeed:1.45,pull:24,inhale:56,gatherGlow:.33,gatherDots:1,amplitude:34,lensWidth:150,aberration:.78,swell:22,blur:18,blurAhead:90,blurBehind:240,lead:130,tail:300,strength:.92,rimWidth:14,rimUnevenness:1,rimStrength:.82,rimSoftness:343,cornerRadius:62,rimPulse:.6,hairlineWidth:1.5,hairlineOpacity:.9,hairlineWhite:.95,hairlineLinger:.47,hairlineFade:3,orientation:.5,particleCount:64,particleSize:1.8,particleReach:150,particleFlight:30,particleGap:24,particleLife:2.19,particleSpread:1,palette:ge.colorful};return a!=="center"?e:ve(Z({},e),{anticipation:.25,travel:3.43,rimFade:2.51,hairlineLinger:.96,strength:.6,rimStrength:.6,aberration:0,gatherGlow:0,gatherDots:0,particleCount:89,particleLife:3.93,particleSpread:.64,palette:ge.green,cornerRadius:48,pull:14.4,inhale:33.6,amplitude:20.4,lensWidth:90,swell:13.2,blur:10.8,blurAhead:54,blurBehind:144,lead:78,tail:180,rimSoftness:205.8,particleReach:90,particleFlight:18,particleGap:11})}function oe(a){return a.anticipation+Math.max(a.travel*.6,a.linger+a.rimFade,a.linger+a.hairlineLinger+a.hairlineFade,a.particleLife)}function ne(a,e,t,o){let r=(n,l,h)=>{let i=1-n;return 3*i*i*n*l+3*i*n*n*h+n*n*n};return n=>{if(n<=0)return 0;if(n>=1)return 1;let l=0,h=1;for(let i=0;i<24;i++){let s=(l+h)/2;r(s,a,t)<n?l=s:h=s}return r((l+h)/2,e,o)}}var Ae=ne(.22,1,.36,1),K=[.22,1,.36,1],be=Ae;function ke(a){var n,l,h,i;let e=(n=a.easeX1)!=null?n:.22,t=(l=a.easeY1)!=null?l:1,o=(h=a.easeX2)!=null?h:.36,r=(i=a.easeY2)!=null?i:1;return e===.22&&t===1&&o===.36&&r===1?Ae:((e!==K[0]||t!==K[1]||o!==K[2]||r!==K[3])&&(K=[e,t,o,r],be=ne(Math.min(Math.max(e,0),1),t,Math.min(Math.max(o,0),1),r)),be)}var we=ne(.42,0,.58,1),x=(a,e,t)=>{let o=Math.min(Math.max((t-a)/(e-a),0),1);return o*o*(3-2*o)};function Ne(){return{ox:0,oy:0,tilt:0,spine:0,radius:0,moved:0,squash:1,time:0,energy:0,swell:0,width:0,height:0,gravity:0,glow:0,clearRadius:0,hairClearRadius:0,rim:0,sparkle:0,flying:0,launched:!1,hasCleared:!1,ring:!1,sideways:!1,hold:0}}var Se=60,Xe=1.4,qe=.22,We=.5,Ge=100,Oe=.45,He=.2,Ye=.55;function ye(a,e,t,o,r,n,l){let h=oe(r),i=Math.min(Math.max(a,0),1)*h,s=i-r.anticipation,p=x(0,Math.max(r.anticipation,.001),i),u=Math.min(Math.max(s/r.travel,0),1),d=ke(r)(u),b=r.type==="center",w=r.type==="horizontal",T=b?1:Xe,M=e.x+e.w/2,f=e.y+e.h/2,E=Math.min(e.w,e.h)/2,v=w?e.h:e.w,R=b?0:Math.max(0,v/2-E),A=w?Math.PI/2:0,F=Math.cos(A),m=Math.sin(A),g=0;if(!b&&n){let N=w?n.y-f:n.x-M;g=Math.min(Math.max(N/Math.max(v/2,1),-1),1)}let y=g*v/2*r.orientation,B=g*r.orientation*Oe,q=A+B,te=x(0,.45,d),W=Math.cos(q),G=Math.sin(q),P=0;for(let N=0;N<4;N++){let fe=(N&1?t:0)-M-y*F,me=(N&2?o:0)-f-y*m;P=Math.max(P,Math.hypot((W*fe+G*me)*T,-G*fe+W*me))}let O=P+(r.swell+Se)*T,H=1-x(He,Ye,u),I=E+Math.max(r.launchGap,0),Y=s<0?I+r.inhale*(1-p):I+(O+Ge-I)*d,z=Math.min(We*Math.max(r.gatherGlow,0),1),_=E-r.rimSoftness,$=P+(r.rimSoftness+r.swell)*T,c=l!=null?l:Ne(),k=x(0,.1,d);return c.ox=M+y*k*F,c.oy=f+y*k*m,c.tilt=A+B*k,c.spine=R*(1-te),c.radius=Y,c.moved=d,c.squash=1+(T-1)*x(0,.5,d),c.time=i,c.energy=x(0,.05,u)*H,c.swell=r.swell*x(0,.3,d),c.width=t,c.height=o,c.gravity=r.pull*p*(1-x(0,qe,s)),c.glow=s<0?z*p:(z+(1-z)*x(0,.07,u))*H,c.clearRadius=_+($-_)*we((s-r.linger)/Math.max(r.rimFade,.01)),c.hairClearRadius=_+($-_)*we((s-r.linger-r.hairlineLinger)/Math.max(r.hairlineFade,.01)),c.rim=r.rimStrength*x(0,.1,u)*(1-x(.9,1,i/h)),c.sparkle=x(0,Math.max(r.anticipation,.001)*.35,i),c.flying=Math.max(s,0),c.launched=s>0,c.hasCleared=Y>O,c.ring=b,c.sideways=w,c.hold=b?E:0,c}var X=7,$e=new Float32Array(X*3),ae=(a,e,t)=>{let o=Math.sin(a*e+t)*43758.5453;return o-Math.floor(o)};function Me(a,e,t,o,r){let n=Math.max(e/2-o,0),l=Math.max(t/2-o,0),h=4*(n+l+.5*Math.PI*o),i=$e;for(let s=0;s<X;s++){let p=ae(s,12.9898,1.3),u=ae(s,78.233,4.1),d=ae(s,39.425,2.7),b=h*(s+.35*p)/X+a*(-22+44*u)*(1+2*r),w=h/X*(.2+.25*d),T=(.25+.3*r)*Math.sin(a*(1.1+1.2*p)*(1+r)+s*2.4);i[s*3]=b,i[s*3+1]=w,i[s*3+2]=(.2+2.6*u)*(1+T)}return i}var Ke=.22,je=.3,V=(a,e,t)=>{let o=Math.sin(a*12.9898+e*78.233+t*37.719)*43758.5453;return o-Math.floor(o)};function Fe(a){let e=[];for(let t=0;t<Math.round(a.particleCount);t++){let o=t+1,r=l=>o*l%1,n=r(.5497004779);e.push({index:o,column:(r(.7548776662)*2-1)*.92,heading:r(.7548776662)*2*Math.PI,pace:.35+.72*Math.sqrt(r(.8191725134)),drift:15+50*r(.6710436067),sway:3+11*r(.4142135624),swayRate:2.5+3.5*r(.7320508076),twinkleRate:8+12*r(.2360679775),phase:r(.6180339887)*2*Math.PI,life:a.particleLife*(.4+.6*r(.6457513111)),size:a.particleSize*(.55+.45*n*n),brightness:.3+.7*r(.6055512755),hop:.16+.14*r(.1231056256),hopOffset:r(.472135955)})}return e}function Pe(a,e,t,o,r={x:0,y:0,a:0}){let n=.5+.5*Math.sin(e.time*a.twinkleRate+a.phase),l=a.brightness*(.7+.3*n),h=Math.min(Math.max(o.particleSpread,0),1),i=t.x+t.w/2,s=t.y+t.h/2;if(!e.launched){let E=e.time/a.hop+a.hopOffset,v=Math.floor(E),R=E-v,A=x(0,.25,R)*(1-x(.55,1,R)),F=1-x(o.anticipation*.75,o.anticipation,e.time),m=e.sparkle*A*F*l*o.gatherDots;if(e.ring){let $=V(a.index,v,1)*2*Math.PI,c=Math.min(t.w,t.h)/2+o.particleGap+o.particleFlight,k=c+Math.max(o.particleReach-c,0)*V(a.index,v,2)-o.particleFlight*R*R;return r.x=i+Math.cos($)*k,r.y=s+Math.sin($)*k,r.a=m,r}let g=(e.sideways?t.h:t.w)/2,y=(e.sideways?t.w:t.h)/2,B=(V(a.index,v,1)*2-1)*(g+24),q=o.particleGap+o.particleFlight,te=q+Math.max(o.particleReach-q,0)*V(a.index,v,2),W=Math.min(t.w,t.h)/2,G=y+te,P=Math.min(Math.max(B,-g+W),g-W),O=e.sideways?i+G:i+B,H=e.sideways?s+B:s-G,I=(e.sideways?i+y:i+P)-O,Y=(e.sideways?s+P:s-y)-H,z=Math.max(Math.hypot(I,Y),1),_=o.particleFlight*R*R;return r.x=O+I/z*_,r.y=H+Y/z*_,r.a=m,r}let p=(1-x(a.life*.55,a.life,e.flying))*l,u=a.sway*Math.sin(a.swayRate*e.flying+a.phase)*Math.min(e.flying/.25,1);if(e.ring){let E=Math.min(t.w,t.h)/2,v=E+((e.radius-E)*a.pace+a.drift*e.flying)*h,R=Math.cos(a.heading),A=Math.sin(a.heading);return r.x=e.ox+R*v-A*u,r.y=e.oy+A*v+R*u,r.a=p,r}let d=Math.min(t.w,t.h)/2,b=1+Ke*e.moved*a.pace*h,w=a.column*(e.sideways?t.h:t.w)/2*b+u,T=(d+(e.radius-d)*a.pace*h)*(1-je*a.column*a.column)+a.drift*e.flying*h,M=Math.cos(e.tilt),f=Math.sin(e.tilt);return r.x=e.ox+M*w+f*T,r.y=e.oy+f*w-M*T,r.a=p,r}function re(a){let e=i=>{let s=i/255;return s<=.04045?s/12.92:Math.pow((s+.055)/1.055,2.4)},[t,o,r]=[e(a[0]),e(a[1]),e(a[2])],n=Math.cbrt(.4122214708*t+.5363325363*o+.0514459929*r),l=Math.cbrt(.2119034982*t+.6806995451*o+.1073969566*r),h=Math.cbrt(.0883024619*t+.2817188376*o+.6299787005*r);return[.2104542553*n+.793617785*l-.0040720468*h,1.9779984951*n-2.428592205*l+.4505937099*h,.0259040371*n+.7827717662*l-.808675766*h]}var ie=`#version 300 es
in vec2 aPos;
out vec2 vUv;
void main() {
  vUv = aPos * 0.5 + 0.5;
  gl_Position = vec4(aPos, 0.0, 1.0);
}`,Ze=`#version 300 es
precision highp float;
in vec2 vUv;
uniform sampler2D uTex;
uniform vec2 uStep;
uniform float uSigma;
out vec4 outColor;
void main() {
  float r = ceil(uSigma * 3.0);
  vec4 acc = vec4(0.0);
  float wsum = 0.0;
  for (float i = -48.0; i <= 48.0; i += 1.0) {
    if (abs(i) > r) continue;
    float w = exp(-0.5 * i * i / (uSigma * uSigma));
    acc += texture(uTex, vUv + uStep * i) * w;
    wsum += w;
  }
  outColor = acc / wsum;
}`,Ve=`#version 300 es
precision highp float;
in vec2 vUv;
uniform sampler2D uTex;
uniform float uLod;
out vec4 outColor;
void main() { outColor = textureLod(uTex, vUv, uLod); }`,Qe=`#version 300 es
precision highp float;
uniform vec2 uSize;
uniform vec2 uPx;
uniform float uF[19];
uniform sampler2D uC0;
uniform sampler2D uC1;
uniform sampler2D uC2;
uniform sampler2D uR0;
uniform sampler2D uR1;
uniform sampler2D uR2;
uniform int uContent;
uniform int uRevealed;
uniform int uLens;
uniform int uLive;
uniform int uSame;
uniform int uRound;
uniform float uFloor;
uniform float uAmplitude;
uniform float uLensWidth;
uniform float uAberration;
uniform float uBlur;
uniform float uBlurAhead;
uniform float uBlurBehind;
uniform float uNear;
uniform vec3 uPal[9];
uniform int uPalCount;
uniform vec3 uAhead;
uniform vec3 uBehind;
uniform float uLead;
uniform float uTail;
uniform float uStrength;
uniform float uRimWidth;
uniform float uRimSoftness;
uniform float uCorner;
uniform float uUneven;
uniform float uPulse;
uniform float uHairW;
uniform float uHairO;
uniform float uHairWhite;
uniform vec3 uLumps[${X}];
out vec4 outColor;

const float coverZone = ${Se.toFixed(1)};
const float PI = 3.14159265;

struct Field { float d; vec2 n; vec2 q; vec2 raw; float g; };

float heldAt(vec2 p) {
  if (uF[16] <= 0.0) return 1.0;
  return smoothstep(uF[16] * 0.9, uF[16] * 1.8, length(p - vec2(uF[0], uF[1])));
}

Field fieldAt(vec2 p) {
  vec2 raw = p - vec2(uF[0], uF[1]);
  float cs = cos(uF[14]), sn = sin(uF[14]);
  vec2 q = vec2(cs * raw.x + sn * raw.y, -sn * raw.x + cs * raw.y);
  float spine = uF[2], radius = uF[3], squash = uF[4], time = uF[5], swell = uF[7];
  float mx = q.x * squash;
  vec2 v = vec2(max(abs(mx) - spine, 0.0), q.y);
  float l = max(length(v), 1e-3);
  vec2 grad = vec2(v.x * sign(q.x) * squash, v.y) / l;
  float g = max(length(grad), 1e-3);
  float bend;
  if (uF[15] > 0.5) {
    float a = atan(q.y, q.x);
    bend = 0.62 * sin(2.0 * a + time * 1.1) + 0.38 * sin(3.0 * a - time * 1.5 + 1.7);
  } else {
    float s = mx * 0.0058;
    bend = 0.62 * sin(s + time * 1.1) + 0.38 * sin(s * 2.1 - time * 1.5 + 1.7);
  }
  vec2 n = grad / g;
  Field o;
  o.d = (l - radius) / g + swell * bend;
  o.n = vec2(cs * n.x - sn * n.y, sn * n.x + cs * n.y);
  o.q = q;
  o.raw = raw;
  o.g = g;
  return o;
}

/* The progressive blur, as the stacked blurred copies: near over sharp, far
   over that, each taking over where the last ends.

   Every read names its level. These calls sit inside branches that differ
   from one pixel to the next, where the derivatives a plain texture() picks
   its mip level from are undefined: along each branch's boundary it would
   read a far smaller level, and draw the boundary as a thin dotted line. */
vec3 side(sampler2D a, sampler2D b, sampler2D c, vec2 s, float tn, float tf) {
  vec2 uv = clamp(s, vec2(0.5), uSize - 0.5) / uSize;
  vec3 col = textureLod(a, uv, 0.0).rgb;
  if (tn > 0.0) col = mix(col, textureLod(b, uv, 0.0).rgb, tn);
  if (tf > 0.0) col = mix(col, textureLod(c, uv, 0.0).rgb, tf);
  return col;
}

const vec3 spectrum[5] = vec3[5](
  vec3(0.571, 0.0, 0.0), vec3(0.343, 0.206, 0.0), vec3(0.086, 0.588, 0.086), vec3(0.0, 0.206, 0.343), vec3(0.0, 0.0, 0.571)
);

vec3 lensed(int which, vec2 s, vec2 split, float tn, float tf) {
  if (dot(split, split) < 0.0625) {
    return which == 0 ? side(uC0, uC1, uC2, s, tn, tf) : side(uR0, uR1, uR2, s, tn, tf);
  }
  vec3 o = vec3(0.0);
  for (int i = 0; i < 5; i++) {
    float along = float(i) / 4.0 * 2.0 - 1.0;
    vec3 c = which == 0 ? side(uC0, uC1, uC2, s + split * along, tn, tf) : side(uR0, uR1, uR2, s + split * along, tn, tf);
    o += c * spectrum[i];
  }
  return o;
}

float continuousRectSDF(vec2 p, vec2 halfSize, float radius) {
  float a = min(radius * 1.528665, min(halfSize.x, halfSize.y));
  vec2 q = abs(p) - (halfSize - a);
  if (q.x <= 0.0 || q.y <= 0.0) return max(abs(p.x) - halfSize.x, abs(p.y) - halfSize.y);
  const float n = 3.26;
  vec2 u = q / a;
  float norm = pow(pow(u.x, n) + pow(u.y, n), 1.0 / n);
  vec2 gg = pow(u / max(norm, 1e-4), vec2(n - 1.0));
  return (norm - 1.0) * a / max(length(gg), 1e-3);
}

/* The area's edge: the continuous corners of an iOS screen, or the circular
   ones CSS draws. */
float edgeSDF(vec2 p, vec2 halfSize, float radius) {
  if (uRound == 0) return continuousRectSDF(p, halfSize, radius);
  float r = min(radius, min(halfSize.x, halfSize.y));
  vec2 q = abs(p) - (halfSize - r);
  return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r;
}

vec2 perimeterAt(vec2 p, vec2 halfSize, float r) {
  float ex = max(halfSize.x - r, 0.0);
  float ey = max(halfSize.y - r, 0.0);
  float arc = 0.5 * PI * r;
  float P = 4.0 * (ex + ey + arc);
  float ax = abs(p.x), ay = abs(p.y);
  if (ax > ex && ay > ey) {
    vec2 v = p - vec2(sign(p.x) * ex, sign(p.y) * ey);
    float a, base;
    if (p.x >= 0.0 && p.y < 0.0) { a = atan(v.x, -v.y); base = ex; }
    else if (p.x >= 0.0) { a = atan(v.y, v.x); base = ex + arc + 2.0 * ey; }
    else if (p.y >= 0.0) { a = atan(-v.x, v.y); base = 3.0 * ex + 2.0 * arc + 2.0 * ey; }
    else { a = atan(-v.y, -v.x); base = 3.0 * ex + 3.0 * arc + 4.0 * ey; }
    return vec2(base + r * clamp(a, 0.0, 0.5 * PI), P);
  }
  bool sideHit = ax > ex ? true : (ay > ey ? false : (halfSize.x - ax) < (halfSize.y - ay));
  if (sideHit) return vec2(p.x >= 0.0 ? ex + arc + (p.y + ey) : 3.0 * ex + 3.0 * arc + 2.0 * ey + (ey - p.y), P);
  return vec2(p.y < 0.0 ? (p.x >= 0.0 ? p.x : P + p.x) : ex + 2.0 * arc + 2.0 * ey + (ex - p.x), P);
}

float rimThickness(float s, float P) {
  float t = 0.08;
  for (int i = 0; i < ${X}; i++) {
    float ds = s - uLumps[i].x;
    ds -= P * floor(ds / P + 0.5);
    float k = ds / uLumps[i].y;
    t += uLumps[i].z * exp(-k * k);
  }
  return t / 1.0498;
}

float dither(vec2 p) { return fract(52.9829189 * fract(dot(p, vec2(0.06711056, 0.00583715)))) - 0.5; }

vec3 paletteAt(float u) {
  float x = fract(u) * float(uPalCount);
  int i = min(int(x), uPalCount - 1);
  int j = i + 1 == uPalCount ? 0 : i + 1;
  float m = fract(x);
  m = m * m * (3.0 - 2.0 * m);
  return mix(uPal[i], uPal[j], m);
}

vec3 oklabToSRGB(vec3 c) {
  float l = c.x + 0.3963377774 * c.y + 0.2158037573 * c.z;
  float m = c.x - 0.1055613458 * c.y - 0.0638541728 * c.z;
  float s = c.x - 0.0894841775 * c.y - 1.2914855480 * c.z;
  l = l * l * l; m = m * m * m; s = s * s * s;
  vec3 lin = clamp(vec3(
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s
  ), 0.0, 1.0);
  return mix(12.92 * lin, 1.055 * pow(lin, vec3(1.0 / 2.4)) - 0.055, step(vec3(0.0031308), lin));
}

void main() {
  vec2 p = vec2(gl_FragCoord.x, uPx.y - gl_FragCoord.y) * (uSize.x / uPx.x);

  if (uLive == 0) {
    outColor = vec4(uRevealed == 1 ? textureLod(uR0, p / uSize, 0.0).rgb : textureLod(uC0, p / uSize, 0.0).rgb, 1.0);
    return;
  }

  Field w = fieldAt(p);
  float energy = uF[6], gravity = uF[10];
  float held = heldAt(p);

  // \u2500\u2500\u2500 The two screens, through the swell (waveLens) \u2500\u2500\u2500
  vec2 s = p;
  vec2 split = vec2(0.0);
  if (uLens == 1) {
    float u = w.d / (uLensWidth * (w.d > 0.0 ? 0.85 : 1.5));
    float lift = exp(-u * u);
    float r = max(length(w.raw), 1.0);
    vec2 swollen = w.n * energy * uAmplitude * lift * held;
    vec2 inward = w.raw / r;
    s = p - swollen + inward * gravity * exp(-r / 900.0) * held;
    split = (swollen - inward * gravity * exp(-r / 240.0) * held) * uAberration;
  }
  // The progressive blur, read where the pixel is (waveBlurMask).
  float bu = w.d / (w.d > 0.0 ? uBlurAhead : uBlurBehind);
  float radius = energy * uBlur * exp(-bu * bu) * held;
  float tn = clamp(radius / max(uNear, 1e-3), 0.0, 1.0);
  tn = tn * tn * (3.0 - 2.0 * tn);
  float tf = clamp((radius - uNear) / max(uBlur - uNear, 1e-3), 0.0, 1.0);
  tf = tf * tf * (3.0 - 2.0 * tf);

  float cover = 1.0;
  if (uContent == 1 && uF[17] > 0.5) cover = smoothstep(-coverZone, coverZone, w.d);
  if (uContent == 0) cover = 0.0;

  // How much of this pixel the canvas owns. All of it when opaque; over a
  // page, only what the wave changes: where the lens moves, splits or blurs
  // the screen, and where the revealed screen has taken over from the
  // content the page is still showing. Each reaches 1 well before its
  // effect can be seen, so the hand-over to the page has no seam.
  float own = uFloor;
  if (own < 1.0) {
    float moved = max(smoothstep(0.03, 0.4, length(s - p)), smoothstep(0.03, 0.4, length(split)));
    own = max(own, max(moved, smoothstep(0.0, 0.6, radius)));
    if (uSame == 0 && uContent == 1) own = max(own, 1.0 - smoothstep(0.9, 1.0, cover));
  }

  vec3 col = vec3(0.0);
  if (own > 0.0) {
    if (uSame == 1) {
      col = lensed(0, s, split, tn, tf);
    } else {
      bool showRevealed = uRevealed == 1 && w.d <= coverZone + 6.0 && cover < 1.0;
      if (showRevealed) col = lensed(1, s, split, tn, tf);
      if (cover > 0.0) col = mix(col, lensed(0, s, split, tn, tf), cover);
    }
  }

  // \u2500\u2500\u2500 The colour (waveBand) \u2500\u2500\u2500
  float d = w.d, time = uF[5], glow = uF[11], rim = uF[13];
  vec2 c = p - uSize * 0.5;
  float inset = max(-edgeSDF(c, uSize * 0.5, uCorner), 0.0);
  bool nearEdge = rim > 0.0 && inset < max(uRimWidth * 2.2 * (1.0 + 1.9 * uUneven), uHairW * 0.5 + 0.75);
  if (glow <= 0.0 && !nearEdge) {
    outColor = vec4((col + dither(gl_FragCoord.xy) / 255.0) * own, own);
    return;
  }
  bool ring = uF[15] > 0.5;
  float turn = atan(w.q.y, w.q.x);
  float along = w.q.x * 0.0068;
  float lobes = ring
    ? 0.5 + 0.5 * sin(2.0 * turn + time * 1.4) * cos(turn - time * 0.7 + 1.2)
    : 0.5 + 0.5 * sin(along * 1.3 + time * 1.4) * cos(along * 0.6 - time * 0.7 + 1.2);
  float bandA = 0.0;
  if (glow > 0.0 && d < uLead) {
    if (d >= 0.0) {
      float k = 1.0 - d / uLead;
      bandA = k * k * k * (k * (k * 6.0 - 15.0) + 10.0);
    } else {
      bandA = pow(1.0 - clamp(-d / (uTail * mix(0.6, 1.3, lobes)), 0.0, 1.0), 2.3);
    }
    bandA *= glow * uStrength * mix(0.6, 1.0, exp(-inset / 140.0)) * held;
  }
  float aroundA = atan(c.y / uSize.y, c.x / uSize.x);
  float rimA = 0.0;
  float hairA = 0.0;
  float shimmer = 0.5;
  if (nearEdge) {
    vec2 edge = perimeterAt(c, uSize * 0.5, uCorner);
    float thickness = 1.0;
    if (uUneven > 0.0) thickness = max(1.0 + (rimThickness(edge.x, edge.y) - 1.0) * uUneven, 0.04);
    float hk = inset / (uRimWidth * thickness);
    float hug = exp(-hk * hk);
    float reached = 1.0 - smoothstep(-uLead * 0.7, uLead * 0.5, d);
    float kept = smoothstep(-uRimSoftness, uRimSoftness, d + (uF[3] - uF[12]) / w.g);
    shimmer = 0.5 + 0.5 * sin(time * 3.4 - edge.x / edge.y * 4.0 * PI);
    rimA = hug * reached * kept * rim * mix(1.0, 0.7 + 0.3 * shimmer, uPulse);
    if (uHairW > 0.0) {
      float line = 1.0 - smoothstep(uHairW * 0.5, uHairW * 0.5 + 0.75, inset);
      float hairKept = smoothstep(-uRimSoftness, uRimSoftness, d + (uF[3] - uF[18]) / w.g);
      hairA = line * reached * hairKept * rim * uHairO
        * mix(0.5, 1.0, smoothstep(0.1, 1.5, thickness))
        * mix(1.0, 0.55 + 0.45 * shimmer, uPulse);
    }
  }
  float a = 1.0 - (1.0 - bandA) * (1.0 - rimA);
  float total = 1.0 - (1.0 - a) * (1.0 - hairA);
  if (total <= 0.0005) {
    outColor = vec4((col + dither(gl_FragCoord.xy) / 255.0) * own, own);
    return;
  }
  float flow = 0.62 + (ring ? turn / (2.0 * PI) : along * 0.2) + time * 0.13 + d * 0.0015 + (ring ? 0.0 : 0.05 * sin(w.q.y * 0.009 + time));
  vec3 lab = paletteAt(flow);
  lab = mix(lab, uAhead, 0.5 * exp(-pow((d - 30.0) / 50.0, 2.0)));
  lab = mix(lab, uBehind, 0.5 * exp(-pow((d + 84.0) / 72.0, 2.0)));
  lab.yz *= 1.22;
  lab = mix(lab, vec3(0.99, 0.0, 0.0), 0.7 * exp(-pow((d + 8.0) / 26.0, 2.0)));
  vec3 rimLab = paletteAt(aroundA / (2.0 * PI) + time * (0.12 + 0.25 * uPulse) + inset * 0.0012);
  rimLab.yz *= 1.1;
  lab = mix(lab, rimLab, rimA / (rimA + bandA + 1e-4));
  vec3 rgb = oklabToSRGB(lab);
  if (hairA > 0.0) {
    vec3 hair = mix(oklabToSRGB(rimLab), vec3(1.0), uHairWhite * (0.5 + 0.5 * shimmer));
    rgb = (rgb * a * (1.0 - hairA) + hair * hairA) / total;
  }
  float noise = dither(gl_FragCoord.xy) * 2.0 / 255.0;
  // The colour over the screens, as the band view over the transition \u2014
  // premultiplied, so it lies as well over the page where the canvas is clear.
  float over = clamp(total + noise, 0.0, 1.0);
  outColor = vec4(col * own * (1.0 - over) + clamp(rgb + noise, 0.0, 1.0) * over, 1.0 - (1.0 - own) * (1.0 - over));
}`,Je=`#version 300 es
in vec3 aDot;
uniform vec2 uSize;
uniform float uPoint;
out float vA;
void main() {
  vec2 clip = vec2(aDot.x / uSize.x * 2.0 - 1.0, 1.0 - aDot.y / uSize.y * 2.0);
  gl_Position = vec4(clip, 0.0, 1.0);
  gl_PointSize = uPoint;
  vA = aDot.z;
}`,et=`#version 300 es
precision highp float;
in float vA;
uniform float uScale;
uniform float uPoint;
out vec4 outColor;
void main() {
  float a = fract(vA);
  float size = floor(vA) / 10.0;
  float r = length(gl_PointCoord - 0.5) * uPoint;
  float edge = size * uScale * 0.5;
  float cov = clamp(edge - r + 0.5, 0.0, 1.0);
  outColor = vec4(vec3(1.0) * a * cov, a * cov);
}`;function Re(a,e,t){let o=a.createShader(e);if(a.shaderSource(o,t),a.compileShader(o),!a.getShaderParameter(o,a.COMPILE_STATUS))throw new Error(`${e===a.VERTEX_SHADER?"vertex":"fragment"} shader: ${a.isContextLost()?"context lost":a.getShaderInfoLog(o)}`);return o}function Q(a,e,t){let o=a.createProgram();if(a.attachShader(o,Re(a,a.VERTEX_SHADER,e)),a.attachShader(o,Re(a,a.FRAGMENT_SHADER,t)),a.bindAttribLocation(o,0,"aPos"),a.bindAttribLocation(o,0,"aDot"),a.linkProgram(o),!a.getProgramParameter(o,a.LINK_STATUS))throw new Error(a.getProgramInfoLog(o)||"link");let r=new Map;return{p:o,loc:n=>(r.has(n)||r.set(n,a.getUniformLocation(o,n)),r.get(n))}}var tt=["uC0","uC1","uC2","uR0","uR1","uR2"],L=7;function Ee(a){let e=a;return{w:e.naturalWidth||e.videoWidth||e.displayWidth||e.width||1,h:e.naturalHeight||e.videoHeight||e.displayHeight||e.height||1}}var J=class{constructor(e,t={}){this.canvas=e,this.screens={content:null,revealed:null},this.blank=null,this.sizePt={w:1,h:1},this.farBlur=-1,this.field=new Float32Array(19),this.dotsSize=0,this.pal=new Float32Array(27),this.palKey=null,this.ahead=new Float32Array(3),this.behind=new Float32Array(3),this.scratches=new Map,this.alpha=!!t.alpha;let o=e.getContext("webgl2",{antialias:!1,premultipliedAlpha:!0,alpha:this.alpha,depth:!1,stencil:!1,preserveDrawingBuffer:!1});if(this.ok=!!o,this.gl=o,!o){this.quad=this.dots=null,this.main=this.blur=this.copy=this.dot=null;return}this.main=Q(o,ie,Qe),this.blur=Q(o,ie,Ze),this.copy=Q(o,ie,Ve),this.dot=Q(o,Je,et),this.quad=o.createBuffer(),o.bindBuffer(o.ARRAY_BUFFER,this.quad),o.bufferData(o.ARRAY_BUFFER,new Float32Array([-1,-1,1,-1,-1,1,1,1]),o.STATIC_DRAW),this.dots=o.createBuffer()}get lost(){return!this.ok||this.gl.isContextLost()}get maxTextureSize(){return this.ok?this.gl.getParameter(this.gl.MAX_TEXTURE_SIZE):0}has(e){return!!this.screens[e]}texture(e,t,o,r=!1){let n=this.gl,l=n.createTexture();return n.bindTexture(n.TEXTURE_2D,l),n.pixelStorei(n.UNPACK_PREMULTIPLY_ALPHA_WEBGL,!1),o?n.texImage2D(n.TEXTURE_2D,0,n.RGBA,n.RGBA,n.UNSIGNED_BYTE,o):n.texImage2D(n.TEXTURE_2D,0,n.RGBA,e,t,0,n.RGBA,n.UNSIGNED_BYTE,null),n.texParameteri(n.TEXTURE_2D,n.TEXTURE_MIN_FILTER,r?n.LINEAR_MIPMAP_LINEAR:n.LINEAR),n.texParameteri(n.TEXTURE_2D,n.TEXTURE_MAG_FILTER,n.LINEAR),n.texParameteri(n.TEXTURE_2D,n.TEXTURE_WRAP_S,n.CLAMP_TO_EDGE),n.texParameteri(n.TEXTURE_2D,n.TEXTURE_WRAP_T,n.CLAMP_TO_EDGE),r&&n.generateMipmap(n.TEXTURE_2D),l}target(e,t){let o=this.gl,r=this.texture(e,t),n=o.createFramebuffer();return o.bindFramebuffer(o.FRAMEBUFFER,n),o.framebufferTexture2D(o.FRAMEBUFFER,o.COLOR_ATTACHMENT0,o.TEXTURE_2D,r,0),{tex:r,fb:n,w:e,h:t}}drop(e){e&&(this.gl.deleteTexture(e.tex),this.gl.deleteFramebuffer(e.fb))}quadDraw(e){let t=this.gl;t.useProgram(e.p),t.bindBuffer(t.ARRAY_BUFFER,this.quad),t.enableVertexAttribArray(0),t.vertexAttribPointer(0,2,t.FLOAT,!1,0,0),t.drawArrays(t.TRIANGLE_STRIP,0,4)}blurred(e,t,o,r,n){let l=this.gl,h=t/this.sizePt.w,i=r*h,s=Math.max(1,Math.round(i/5)),p=Math.max(1,Math.round(t/s)),u=Math.max(1,Math.round(o/s)),d=n;(!d||d.w!==p||d.h!==u)&&(this.drop(d),d=this.target(p,u));let b=this.scratch(p,u);l.viewport(0,0,p,u),l.bindFramebuffer(l.FRAMEBUFFER,d.fb),l.activeTexture(l.TEXTURE0),l.bindTexture(l.TEXTURE_2D,e),l.useProgram(this.copy.p),l.uniform1i(this.copy.loc("uTex"),0),l.uniform1f(this.copy.loc("uLod"),Math.log2(s)),this.quadDraw(this.copy);let w=i/s;return l.useProgram(this.blur.p),l.uniform1i(this.blur.loc("uTex"),0),l.uniform1f(this.blur.loc("uSigma"),Math.max(w,.01)),l.bindFramebuffer(l.FRAMEBUFFER,b.fb),l.bindTexture(l.TEXTURE_2D,d.tex),l.uniform2f(this.blur.loc("uStep"),1/p,0),this.quadDraw(this.blur),l.bindFramebuffer(l.FRAMEBUFFER,d.fb),l.bindTexture(l.TEXTURE_2D,b.tex),l.uniform2f(this.blur.loc("uStep"),0,1/u),this.quadDraw(this.blur),l.bindFramebuffer(l.FRAMEBUFFER,null),d}scratch(e,t){let o=`${e}x${t}`,r=this.scratches.get(o);return r||(r=this.target(e,t),this.scratches.set(o,r)),r}setScreen(e,t,o,r,n="content"){if(!this.ok)return;let l=this.gl,{w:h,h:i}=Ee(e);this.sizePt.w=t,this.sizePt.h=o;let s=this.screens[n];s&&(s.w!==h||s.h!==i)&&(this.dropScreen(s),s=null),s?(l.bindTexture(l.TEXTURE_2D,s.sharp),l.pixelStorei(l.UNPACK_PREMULTIPLY_ALPHA_WEBGL,!1),l.texImage2D(l.TEXTURE_2D,0,l.RGBA,l.RGBA,l.UNSIGNED_BYTE,e),l.generateMipmap(l.TEXTURE_2D)):s={sharp:this.texture(h,i,e,!0),near:null,far:null,w:h,h:i},s.near=this.blurred(s.sharp,s.w,s.h,L,s.near),s.far=this.blurred(s.sharp,s.w,s.h,Math.max(r,L),s.far),this.screens[n]=s,this.farBlur=r}setSize(e,t){this.sizePt.w=Math.max(e,1),this.sizePt.h=Math.max(t,1)}clearScreen(e){this.ok&&(this.dropScreen(this.screens[e]),this.screens[e]=null)}dropScreen(e){e&&(this.gl.deleteTexture(e.sharp),this.drop(e.near),this.drop(e.far))}patchScreen(e,t,o,r){if(!this.ok)return;let n=this.screens[e];if(!n)return;let{w:l,h}=Ee(t);if(o<0||r<0||o+l>n.w||r+h>n.h)return;let i=this.gl;i.bindTexture(i.TEXTURE_2D,n.sharp),i.pixelStorei(i.UNPACK_PREMULTIPLY_ALPHA_WEBGL,!1),i.texSubImage2D(i.TEXTURE_2D,0,o,r,i.RGBA,i.UNSIGNED_BYTE,t),i.generateMipmap(i.TEXTURE_2D)}reblur(e){if(!this.ok)return;let t=this.screens[e];t&&(t.near=this.blurred(t.sharp,t.w,t.h,L,t.near),t.far=this.blurred(t.sharp,t.w,t.h,Math.max(this.farBlur,L),t.far))}setBlur(e){if(!(!this.ok||e===this.farBlur)){this.farBlur=e;for(let t of[this.screens.content,this.screens.revealed])t&&(t.far=this.blurred(t.sharp,t.w,t.h,Math.max(e,L),t.far))}}clear(){if(!this.ok)return;let e=this.gl;e.bindFramebuffer(e.FRAMEBUFFER,null),e.viewport(0,0,this.canvas.width,this.canvas.height),e.clearColor(0,0,0,0),e.clear(e.COLOR_BUFFER_BIT)}blankTexture(){if(!this.blank){let e=this.gl;this.blank=e.createTexture(),e.bindTexture(e.TEXTURE_2D,this.blank),e.texImage2D(e.TEXTURE_2D,0,e.RGBA,1,1,0,e.RGBA,e.UNSIGNED_BYTE,new Uint8Array(4)),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_MIN_FILTER,e.NEAREST),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_MAG_FILTER,e.NEAREST)}return this.blank}render(e,t,o,r,n={}){var R,A,F;if(!this.ok)return;let l=this.screens.content;if(!l&&!this.alpha)return;if(!e&&this.alpha){this.clear();return}let h=n.same?l:(R=this.screens.revealed)!=null?R:l,i=this.gl,s=this.canvas.width,p=this.canvas.height;i.bindFramebuffer(i.FRAMEBUFFER,null),i.viewport(0,0,s,p),i.disable(i.BLEND);let u=this.main;i.useProgram(u.p);let d=l?null:this.blankTexture();for(let m=0;m<6;m++){let g=m<3?l:h,y=g?m%3===0?g.sharp:m%3===1?g.near.tex:g.far.tex:d;i.activeTexture(i.TEXTURE0+m),i.bindTexture(i.TEXTURE_2D,y),i.uniform1i(u.loc(tt[m]),m)}i.uniform2f(u.loc("uSize"),this.sizePt.w,this.sizePt.h),i.uniform2f(u.loc("uPx"),s,p);let b=!!e;if(i.uniform1i(u.loc("uLive"),b?1:0),!e){i.uniform1i(u.loc("uRevealed"),0),this.quadDraw(u);return}let w=l?Math.min(Math.max((A=n.gain)!=null?A:1,0),1):0,T=e.energy*w,M=e.gravity*w,f=this.field;f[0]=e.ox,f[1]=e.oy,f[2]=e.spine,f[3]=e.radius,f[4]=e.squash,f[5]=e.time,f[6]=T,f[7]=e.swell,f[8]=e.width,f[9]=e.height,f[10]=M,f[11]=e.glow,f[12]=e.clearRadius,f[13]=e.rim,f[14]=e.tilt,f[15]=e.ring?1:0,f[16]=e.hold,f[17]=e.launched?1:0,f[18]=e.hairClearRadius,i.uniform1fv(u.loc("uF"),f);let E=T>0;i.uniform1i(u.loc("uContent"),e.hasCleared?0:1),i.uniform1i(u.loc("uRevealed"),e.launched?1:0),i.uniform1i(u.loc("uLens"),E||M>0?1:0),i.uniform1i(u.loc("uSame"),n.same||h===l?1:0),i.uniform1i(u.loc("uRound"),n.round?1:0),i.uniform1f(u.loc("uFloor"),Math.min(Math.max((F=n.floor)!=null?F:this.alpha?0:1,0),1)),i.uniform1f(u.loc("uAmplitude"),t.amplitude),i.uniform1f(u.loc("uLensWidth"),t.lensWidth),i.uniform1f(u.loc("uAberration"),t.aberration),i.uniform1f(u.loc("uBlur"),E?Math.max(t.blur,L):0),i.uniform1f(u.loc("uBlurAhead"),t.blurAhead),i.uniform1f(u.loc("uBlurBehind"),t.blurBehind),i.uniform1f(u.loc("uNear"),L);let v=Math.min(t.palette.colors.length,9);if(this.palKey!==t.palette){this.palKey=t.palette;for(let m=0;m<v;m++)this.pal.set(re(t.palette.colors[m]),m*3);this.ahead.set(re(t.palette.ahead)),this.behind.set(re(t.palette.behind))}if(i.uniform3fv(u.loc("uPal"),this.pal),i.uniform1i(u.loc("uPalCount"),Math.max(v,1)),i.uniform3fv(u.loc("uAhead"),this.ahead),i.uniform3fv(u.loc("uBehind"),this.behind),i.uniform1f(u.loc("uLead"),t.lead),i.uniform1f(u.loc("uTail"),t.tail),i.uniform1f(u.loc("uStrength"),t.strength),i.uniform1f(u.loc("uRimWidth"),t.rimWidth),i.uniform1f(u.loc("uRimSoftness"),t.rimSoftness),i.uniform1f(u.loc("uCorner"),t.cornerRadius),i.uniform1f(u.loc("uUneven"),t.rimUnevenness),i.uniform1f(u.loc("uPulse"),t.rimPulse),i.uniform1f(u.loc("uHairW"),t.hairlineWidth),i.uniform1f(u.loc("uHairO"),t.hairlineOpacity),i.uniform1f(u.loc("uHairWhite"),t.hairlineWhite),i.uniform3fv(u.loc("uLumps"),o),this.quadDraw(u),r&&r.count>0){let m=this.dot;i.enable(i.BLEND),i.blendFunc(i.ONE,i.ONE_MINUS_SRC_ALPHA),i.useProgram(m.p),i.uniform2f(m.loc("uSize"),this.sizePt.w,this.sizePt.h);let g=s/this.sizePt.w;i.uniform1f(m.loc("uScale"),g),i.uniform1f(m.loc("uPoint"),Math.ceil((t.particleSize+1)*g)+2),i.bindBuffer(i.ARRAY_BUFFER,this.dots),this.dotsSize<r.data.length&&(i.bufferData(i.ARRAY_BUFFER,r.data.byteLength,i.DYNAMIC_DRAW),this.dotsSize=r.data.length),i.bufferSubData(i.ARRAY_BUFFER,0,r.data,0,r.count*3),i.enableVertexAttribArray(0),i.vertexAttribPointer(0,3,i.FLOAT,!1,0,0),i.drawArrays(i.POINTS,0,r.count),i.disable(i.BLEND)}}prime(e,t,o,r,n={}){if(!this.ok)return;let l=this.gl;l.enable(l.SCISSOR_TEST),l.scissor(0,0,1,1),this.render(e,t,o,r,n),l.disable(l.SCISSOR_TEST),this.clear()}dispose(){if(!this.ok)return;let e=this.gl;this.dropScreen(this.screens.content),this.dropScreen(this.screens.revealed),this.screens={content:null,revealed:null},this.blank&&e.deleteTexture(this.blank),this.blank=null;for(let t of this.scratches.values())this.drop(t);this.scratches.clear();for(let t of[this.main,this.blur,this.copy,this.dot])e.deleteProgram(t.p);e.deleteBuffer(this.quad),e.deleteBuffer(this.dots)}};var at={ARRAY_BUFFER:34962,BLEND:3042,CLAMP_TO_EDGE:33071,COLOR_ATTACHMENT0:36064,COLOR_BUFFER_BIT:16384,DYNAMIC_DRAW:35048,FLOAT:5126,FRAGMENT_SHADER:35632,FRAMEBUFFER:36160,LINEAR:9729,LINEAR_MIPMAP_LINEAR:9987,LINK_STATUS:35714,COMPILE_STATUS:35713,MAX_TEXTURE_SIZE:3379,NEAREST:9728,ONE:1,ONE_MINUS_SRC_ALPHA:771,POINTS:0,RGBA:6408,SCISSOR_TEST:3089,STATIC_DRAW:35044,TEXTURE0:33984,TEXTURE_2D:3553,TEXTURE_MAG_FILTER:10240,TEXTURE_MIN_FILTER:10241,TEXTURE_WRAP_S:10242,TEXTURE_WRAP_T:10243,TRIANGLE_STRIP:5,UNSIGNED_BYTE:5121,UNPACK_PREMULTIPLY_ALPHA_WEBGL:37441,VERTEX_SHADER:35633},ce=[],rt=1,ee=Z({},at);function U(a,e){ce.push([a,...e])}for(let a of["activeTexture","attachShader","bindAttribLocation","bindBuffer","bindFramebuffer","bindTexture","blendFunc","clear","clearColor","compileShader","deleteBuffer","deleteFramebuffer","deleteProgram","deleteTexture","disable","drawArrays","enable","enableVertexAttribArray","framebufferTexture2D","generateMipmap","linkProgram","scissor","shaderSource","texParameteri","uniform1f","uniform1i","uniform2f","useProgram","vertexAttribPointer","viewport"])ee[a]=(...e)=>U(a,e);for(let a of["createBuffer","createFramebuffer","createProgram","createShader","createTexture","getUniformLocation"])ee[a]=(...e)=>{let t=rt++;return U(a,[t,...e]),t};Object.assign(ee,{getProgramParameter:()=>!0,getShaderParameter:()=>!0,getParameter:()=>4096,isContextLost:()=>!1,pixelStorei:()=>{},texImage2D:(...a)=>U("texImage2D",a.length===6?[]:a),bufferData:(a,e,t)=>U("bufferData",[a,typeof e=="number"?e:Array.from(e),t]),bufferSubData:(a,e,t,o,r)=>U("bufferSubData",[a,e,Array.from(t.subarray(o,o+r))]),uniform1fv:(a,e)=>U("uniform1fv",[a,Array.from(e)]),uniform3fv:(a,e)=>U("uniform3fv",[a,Array.from(e)])});var le,C,S,se,ue,he,D;function it(a,e,t,o){let r=Math.min(2.2,Math.max(.6,Math.sqrt(a*e/334836)));C={width:a/r,height:e/r},S=Te("vertical"),S.cornerRadius=0,S.hairlineWidth/=Math.sqrt(r),S.particleSize/=Math.sqrt(r),se={x:(a/2-24)/r,y:(e-18)/r,w:48/r,h:18/r},ue=oe(S),he=Fe(S),D={data:new Float32Array(he.length*3),count:0};let n={width:t,height:o,getContext:()=>ee};return le=new J(n,{alpha:!0}),le.setScreen(n,C.width,C.height,S.blur),{duration:ue,commands:ce.splice(0)}}function ot(a){let e=Math.min(1,a/ue),t=ye(e,se,C.width,C.height,S),o=Me(t.time,C.width,C.height,S.cornerRadius,S.rimPulse);D.count=0;let r={x:0,y:0,a:0};for(let n of he){if(Pe(n,t,se,S,r),r.a<=.002)continue;let l=D.count++*3;D.data[l]=r.x,D.data[l+1]=r.y,D.data[l+2]=Math.floor(n.size*10)+Math.min(r.a,.999)}return le.render(t,S,o,D,{gain:1,floor:0,round:!0,same:!0}),{cleared:t.hasCleared,commands:ce.splice(0)}}return ze(nt);})();
