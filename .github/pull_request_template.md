## 关联 Issue / Related Issue

<!-- 建议先创建或关联 Issue。填写 `Closes #123` 可在 PR 合并后自动关闭对应 Issue。 -->
<!-- Link an existing issue when possible. Use `Closes #123` to close it automatically after merge. -->

Closes #

## 改动说明 / Summary

<!-- 说明问题背景、改动内容及采用此方案的原因。 -->
<!-- Explain the problem, what changed, and why this approach was chosen. -->

- 

## 改动类型 / Type of Change

- [ ] Bug 修复 / Bug fix
- [ ] 新功能 / New feature
- [ ] 界面或交互调整 / UI or UX change
- [ ] 重构或性能优化 / Refactor or performance improvement
- [ ] 文档或翻译 / Documentation or translation
- [ ] 其他 / Other

## 验证 / Verification

<!-- 每个改动的行为填一行。写明用例、命令或复现步骤、预期结果，以及实际结果或证据链接。 -->
<!-- Add a row for each changed behavior. Include the test name, command or reproduction steps, the expected result, and the actual result or evidence link. -->
<!-- 结果使用 Pass、Fail 或 Not run。不适用的行可删除。用模拟数据替代真实服务时请注明。 -->
<!-- Use Pass, Fail or Not run. Remove rows that do not apply. Note when you used fixtures or mocks for a live service. -->

| 环境 / Environment | 命令或操作步骤 / Command or steps | 预期结果 / Expected result | 实际结果或证据 / Result or evidence |
| --- | --- | --- | --- |
| 本地自动化 / Local automated | | | Not run |
| Windows CI (offscreen) | | | Not run |
| Ubuntu 桌面 / Ubuntu desktop | | | Not run |
| Windows 桌面 / Windows desktop | | | Not run |

<!-- 动画改动请记录系统、渲染后端，以及可见时的开始、运行和结束状态。Windows CI offscreen 的结果仅适用于自动化测试覆盖的行为。 -->
<!-- For animation changes, record the OS and rendering backend and check the visible start, running, and end states. Windows CI runs offscreen and reports results for covered automated cases. -->

## 截图或录屏 / Screenshots or Recordings

<!-- 界面改动必须提供修改前后截图或录屏；不适用时填写 N/A。 -->
<!-- UI changes must include before/after screenshots or a recording. Write N/A if not applicable. -->

N/A

## 提交检查 / Checklist

- [ ] 已同步上游仓库的最新默认分支并处理冲突。/ Synchronized with the latest upstream default branch and resolved conflicts.
- [ ] 只提交与当前问题有关的文件，不包含编辑器配置、临时文件、运行产物、个人配置或无关格式化。/ Included only files related to this change; no editor settings, temporary files, runtime output, personal configuration, or unrelated formatting.
- [ ] 代码遵循仓库现有结构和风格，不包含调试输出、注释掉的旧代码、未使用导入、死代码或临时兼容逻辑。/ Followed existing repository patterns and removed debug output, commented-out old code, unused imports, dead code, and temporary compatibility logic.
- [ ] 已更新所有受影响的调用方，以及必要的测试、文档和中英文内容。/ Updated all affected callers and any necessary tests, documentation, and Chinese/English content.
- [ ] 已验证实际改动，并在上方写明验证命令、步骤和结果。/ Verified the actual change and documented the commands, steps, and results above.
- [ ] 已确认提交内容不包含 API Key、Token、Cookie、账号、个人路径或其他敏感信息。/ Confirmed that the PR contains no API keys, tokens, cookies, accounts, personal paths, or other sensitive information.
