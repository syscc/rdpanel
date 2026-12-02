# RD Panel 简体中文镜像

`syscc/rdpanel:latest` 面向使用 RD Panel 的中文管理员，提供 `linux/amd64` 和 `linux/arm64` 镜像。使用上游部署说明和 Compose 配置，只需将镜像名改为：

```sh
docker pull syscc/rdpanel:latest
```

每个正式版另有 `<版本号>-zh-cn` 标签。不发布名为 `zh-cn` 的 Docker 标签。若要锁定部署或回退，在 Actions 摘要中找到已验证的多架构摘要，使用 `syscc/rdpanel@sha256:…`。同一正式版的版本标签可能因补译而更新。

## 源码与翻译

`main` 保留 [上游 RD Panel](https://github.com/bropines/rdpanel) 的原始历史。`zh-cn` 是独立的维护分支，只包含[简体中文覆盖层](overlay/README.md)、构建/测试代码和同步状态，不更改 RustDesk 协议、API 或数据库。管理员可在语言菜单切换简体中文、English 或 Русский；新增未译键使用该正式版的英文，Actions 摘要会列出键名。

## 检查与发布

将 fork 默认分支设为 `zh-cn` 并启用 Actions 后，工作流每天北京时间 **03:17** 检查；也可从该分支手动运行，或推送覆盖层/构建变更触发。它只跟踪上游已发布的最新稳定 Release（`v主.次.补丁`），不跟踪 `edge`、草稿、预发布或仅有 Git tag 的版本。

1. 首次或发现新正式版时，捕获该轮上游 `main` SHA 和 release tag 对应的提交。仅当 fork `main` 可快进或已经在目标时，原子更新 `main` 与 [.sync/release.json](.sync/release.json)。只有 `main` 前进不会触发同步或重建。分支分叉、保护规则或 GitHub 对修改 workflow 文件的权限限制会使同步报错；不会强推或自动放宽保护。
2. 镜像判定独立于同步状态。上游 GHCR 的版本与 `latest` 必须是相同的多架构 index。不存在时等待；源 SHA、基础摘要、覆盖层/工作流/测试内容变化或成品缺失时构建；两个公开标签已经正确则跳过。只少 `latest` 时复核已验证版本并修复，不重编。
3. 两个原生 Linux runner 从同一 release SHA 构建内嵌 UI 的 `rdpanel`；复用该 tag 的 Dockerfile 编译阶段和组件版本信息，仅替换官方基础镜像中的 `/usr/bin/rdpanel`。保留上游 hbbs/hbbr、s6、CLI wrapper、健康检查、权限、OCI 标签及许可证。每个架构都验证编译输入、基础层、健康检查和真实浏览器登录/语言切换，然后上传同一 OCI 产物。
4. 只有通过检查的、受信任的 `zh-cn` 发布作业使用 `DOCKERHUB_USERNAME` / `DOCKERHUB_TOKEN` 向固定的 `docker.io/syscc/rdpanel` 写入。版本标签先发布，重新检查正式版、源码、官方摘要和当前汉化树后，才将原样的 index 推为 `latest`。中途失败不会把未经验证的产物推成 `latest`；下次按实际标签重试。若首推受 Docker Hub 的仓库创建/写入策略限制，请管理员确认目标公开库和权限，不需要把凭据交给测试作业。

## 本地验证

```sh
python3 -B -m unittest discover -s tests -v
actionlint .github/workflows/publish.yml
```

纯 Python/Git 测试不需要网络。将 `regctl`（CI 固定为 v0.11.7）放到 `PATH` 会额外实测两架构 OCI 目录间的按摘要复制和标签推广，无需 Docker Hub。翻译、Vitest 和浏览器测试见 [overlay/README.md](overlay/README.md)。完整双架构容器冒烟由 Actions 在临时容器上执行，不部署在线服务。
