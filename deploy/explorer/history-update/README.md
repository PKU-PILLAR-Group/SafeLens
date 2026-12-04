# 默认隐藏历史：仅更新前端网页

行为：

- 新打开首页时聊天历史为空，不自动恢复 localStorage 中的历史，也不自动扫描后台全量 run 列表。
- 当前页面访问期间生成、导入的记录仍可使用，新建聊天后也能切回本次访问的会话。
- 刷新首页、关闭后重新打开或新标签页进入时，默认不再列出之前的历史。
- 保存的后端结果文件不删除；浏览器现有归档在原有容量策略下保留，不因隐藏而清空。
- 明确打开带 run/sample 的链接时，仍可加载指定结果及必要的父记录，不列出其他历史。
- 内置演示数据仍可用于分析，但不再作为 Chat 历史条目展示。

仅改展示/自动发现策略，不是多用户鉴权。知道历史 ID 的调用者仍可能经 API 读取结果；
若要求真正的用户数据隔离，还需要服务端用户/会话绑定和访问授权。

## 无需重建，更新现有容器

在前端宿主机执行，容器名按实际替换。先保存原网页用于回滚，再先复制 assets，最后替换 index：

```bash
tar -xzf safelens-history-ui-update-20261105.tar.gz
docker cp safelens-frontend-v8:/usr/share/nginx/html ./safelens-web-backup-20261105
docker cp safelens-history-ui-update/web/assets/. safelens-frontend-v8:/usr/share/nginx/html/assets/
docker cp safelens-history-ui-update/web/index.html safelens-frontend-v8:/usr/share/nginx/html/index.html
```

不用重启 nginx、gateway 或九鼎 job，不改 jrun.yaml/FRP/nginx，也不会覆盖临时 HTTP 提交补丁。
复制后浏览器强制刷新，打开普通首页（不要用带 run/sample 的深链接），历史应为空。
进行一次生成可见本次记录；刷新首页后历史为空；后端保存的文件仍存在。

容器内网页的修改会随删除容器而丢失。需要长期保存时，用下面的增量镜像构建方式。

## 生成持久镜像（可选）

本包 web 已编译，不需要 npm、联网或后端依赖。进入解压目录，在已有前端镜像上构建：

```bash
cd safelens-history-ui-update
docker build --pull=false --network=none --build-arg BASE_IMAGE=safelens-explorer-frontend:split-v8-idle-control -t safelens-explorer-frontend:split-v9-session-history .
```

BASE_IMAGE 换成服务器实际已有的前端镜像。启动时继续沿用现有环境变量、挂载、端口以及
`/opt/venv/bin/python /opt/safelens/deploy/explorer/run_frontend.py` 命令。
新镜像只复制网页资源，不会把旧容器中手动修改的 gateway.py、jrun.yaml 自动带入；这些需要挂载或另行恢复。
切勿直接把已注入凭证的运行容器 commit 成公开镜像。

## 源码与验证

source/ 中提供本次修改的两个 TSX/TS 文件及相关浏览器测试，可覆盖对应源码后自行构建。
TypeScript/Vite 构建通过；聊天页面 24 项 Chromium 测试通过，覆盖新访问、刷新、新标签页、
当前记录保存/恢复、steering、归因、patching、NLA 及移动端布局。
这里只修改历史展示，不能解决 HTTP 413；413 需另外调整实际拦截请求的外层 nginx。
