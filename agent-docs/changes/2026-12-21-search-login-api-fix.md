# 2026-12-21 搜索 / 登录接口修复记录

## 背景

用户反馈应用“用不了了”，怀疑是代理问题或下载接口变更。实际症状：

- 登录失败，重新登录也不行
- 搜索没有结果（尤其是本地索引里没有的作品）
- 部分漫画显示权限不足 / 章节为空

## 根因

### 1. 搜索接口变更（与代理无关）

- 旧接口 `GET /app/v1/search/comic` 已返回 `404 page not found`
- 官网移动端当前使用：

  ```text
  GET /app/v1/search/index?keyword=...&source=0&page=1&size=20
  ```

- 响应结构也变了：
  - 列表在 `data.list`（旧代码读 `data.data`）
  - 漫画 ID 用 `id`，`comic_id` 经常为 `0`
  - `authors` 是字符串（旧代码按数组处理）
  - `status` 是字符串

### 2. 代理 / TUN 影响

- 本机 Clash Verge 开启 TUN + fake-IP，zaimanhua 域名解析到 `198.18.5.x`
- `account-api.zaimanhua.com`（旧登录域名）TLS 握手 EOF；直连真实 IP 也超时
- `manhua.zaimanhua.com`（旧网页搜索 fallback）走 Clash 时 TLS EOF；强制真实 IP 直连返回 200
- `m.zaimanhua.com` 需要走代理，其同源 `/lpi`（登录）和 `/api`（业务接口）路径可用
- `v4api.zaimanhua.com`、`images.zaimanhua.com` 正常

### 3. 本地 token 过期

- `config.json` 中的 JWT `exp` 为 2026-05-20，已过期
- 旧逻辑只判断 token 是否存在，不校验过期，导致界面显示已登录、实际按匿名权限处理

## 修改内容

### `zaimanhua/services/api.py`

- `search_api` 改用 `/app/v1/search/index`，适配 `data.list` / `id` / 字符串字段
- v4api 请求异常或不可用时，自动回退到
  `https://m.zaimanhua.com/api/app/v1/search/index`
- `login` 在 `account-api.zaimanhua.com` 失败或异常时，自动回退到
  `https://m.zaimanhua.com/lpi/v1/login/passwd`
- `search_dynamic` 不再回退到 `manhua.zaimanhua.com` 网页爬取（域名在常见代理分流下不可用）

### `zaimanhua/backend/app_services/auth_service.py`

- `get_session` 解析 JWT 的 `exp`，过期时清空 token、写回配置并返回未登录
- 无法解析的 token 维持旧行为，避免影响非 JWT 场景

### 测试与文档

- 新增测试：新搜索接口解析、搜索 m 站兜底、登录 fallback、过期 token 清理
- 修复 `tests/test_search_service.py` 在 Windows 上因 `st_mtime_ns` 粒度过粗导致的 flaky 测试
- `AGENTS.md` 记录 2026-12 的上游接口事实
- `.gitignore` 忽略本地状态：`/config.json`、`/library_cache.json`、`/queue.json`

## 验证

- `python -m pytest -q` → `62 passed`
- 实网冒烟：
  - 搜索“下垂眼” → `89684 下垂眼小剧场`、`69331 下垂眼`
  - 详情 → 20 章
  - 章节 → 7 张图片 URL
  - 图片下载 → 157 KB JPEG
- 打包验证：
  - `build_exe.bat` 成功
  - `dist/hugo-zaimanhua/hugo-zaimanhua.exe` 启动后 `GET /api/auth/session` 返回 200

## 使用注意

- 当前网络下**不要关闭 Clash / TUN**：登录 fallback 依赖 `m.zaimanhua.com` 走代理
- 旧 token 已过期，需要重新登录；新代码会自动清理过期 token
- 旧的 `config.json` token 仍存在于历史提交 `5167817`（已过期）；如需彻底移除需重写 git 历史
- 打包产物是 **onedir**，必须整体分发 `dist/hugo-zaimanhua/`，不能只拷 exe

## 相关提交

- `616fdd4` 修复搜索接口与登录入口，停止跟踪本地状态文件
