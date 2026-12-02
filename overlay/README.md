# RD Panel 简体中文覆盖层

从受信任的覆盖层仓库执行 `bash overlay/apply.sh SOURCE_DIR`。`SOURCE_DIR` 是独立解包或检出的上游正式版源码根目录，不是 fork 的工作区。应用只需要 Bash、Git 和 Python 3.8+，不访问网络，不运行上游脚本。相同内容可以重复应用；遇到不能应用的补丁、部分应用的文件或上游已注册的中文资源时，脚本会报错并要求人工核对。

维护时只改 `zh.json`。`baseline-v0.17.1.keys` 固定了 `4d17c84a629b308a25a4b634d88b63889687ea2c` 的 1,670 个中文必需键，对应 1,707 个英文叶子键。中文仅需 `_other` 复数形式；`language.zh` 为覆盖层自己的菜单项。脚本对比当前英文资源的插值与组件占位符，按需生成资源，不把英文复制进中文词典。新增未译词条使用该版本的英文回退，同时在标准输出和可选的 `GITHUB_STEP_SUMMARY` 中列出实际缺译键。补译时不需要修改基线清单。

语言选择沿用上游 `rdpanel-lang` 偏好和浏览器检测，支持 `zh-CN`。独立 API 文档页的面板文案也随之切换。邮件正文的语言由后端决定；第三方 rdweb 会话控件和 Swagger UI 自身的界面不在本覆盖层范围内。

```bash
# SRC：干净的 v0.17.1 临时源码检出；在应用之前执行离线合同测试。
OVERLAY=$(cd overlay && pwd -P)
python3 -I "$OVERLAY/tests/test_apply.py" "$SRC" -v
bash "$OVERLAY/apply.sh" "$SRC"
(cd "$SRC/web" && npm ci && npm test && npm run build)

# 可选：本机 Chromium 冒烟检查。只绑定随机回环端口，使用独立的临时浏览器配置。
# 已安装 Playwright Chromium 时不用指定 channel；使用系统 Chrome 时设 PLAYWRIGHT_CHANNEL=chrome。
(cd "$SRC/web" && npm run build:mock && node --input-type=module < "$OVERLAY/tests/browser.mjs")
```
