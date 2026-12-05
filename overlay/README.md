# RD Panel 简体中文覆盖层

从受信任的覆盖层仓库执行 `bash overlay/apply.sh SOURCE_DIR`。`SOURCE_DIR` 是独立解包或检出的上游正式版源码根目录，不是 fork 的工作区。应用只需要 Bash、Git 和 Python 3.8+，不访问网络，不运行上游脚本。相同内容可以重复应用；遇到不能应用的补丁、部分应用的文件或上游已注册的中文资源时，脚本会报错并要求人工核对。

覆盖层只合并 `web/src/i18n/locales/zh.json`，不修改上游业务源码、邮件后端、数据库或 rdweb 控件。v0.21.0 起上游会从 `locales/*.json` 自动发现语言，因此新增 `zh.json` 即可出现在语言菜单并支持浏览器的 `zh-CN` 检测。

`baseline-v0.17.1.keys` 固定了 1,670 个中文必需键。脚本保留上游中文资源的已有内容，使用覆盖层翻译覆盖同名键，并把新英文键写入中文文件作为英文回退；输出会报告实际英文叶子键、翻译数和回退数。邮件正文语言、第三方 rdweb 控件和后端设置继续使用上游行为。

```bash
# SRC：干净的上游正式版源码检出；在应用之前执行离线合同测试。
OVERLAY=$(cd overlay && pwd -P)
python3 -I "$OVERLAY/tests/test_apply.py" "$SRC" -v
bash "$OVERLAY/apply.sh" "$SRC"
(cd "$SRC/web" && npm ci && npm test -- --run && npm run build)

# 可选：本机 Chromium 冒烟检查。只绑定随机回环端口，使用独立的临时浏览器配置。
# 已安装 Playwright Chromium 时不用指定 channel；使用系统 Chrome 时设 PLAYWRIGHT_CHANNEL=chrome。
(cd "$SRC/web" && npm run build:mock && node --input-type=module < "$OVERLAY/tests/browser.mjs")
```
