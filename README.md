# 匿名实时聊天室

一个不用注册的匿名聊天网页：打开就能聊，身份是随机昵称 + emoji 头像，
存在浏览器本地。基于 Flask + Socket.IO，消息存 TiDB Cloud（MySQL 兼容），
部署在 Railway 免费额度上。

线上地址：https://qihaivip-python-mysql-production.up.railway.app

## 功能

- 🌐 公开大厅，所有人进来就能聊
- 👥 建群 / 邀请码或邀请链接进群
- 💬 点击在线的人发起私聊
- @ 艾特：输入 `@` 自动补全在线的人，也支持 `@所有人`，被 @ 会有提醒
- 😀 emoji 表情面板
- 🐱 表情包：内置表情包、上传自己的表情包、收藏别人发的图片为表情
- 🖼️ 发图片（支持粘贴截图），自动压缩
- ↩️ 回复引用、❤️ 表情反应、撤回（5 分钟内）
- 👀 在线列表、正在输入提示、未读数和 @ 提醒、提示音
- 🎭 随时改昵称和头像，完全匿名

## 结构

- `app.py` —— Flask + Socket.IO 后端；房间、消息、反应存 TiDB，
  没配置数据库时自动用内存演示模式
- `templates/index.html`、`static/style.css`、`static/app.js` —— 前端
- `railway.json` / `Procfile` —— Railway 启动命令
  （gunicorn gthread 多线程，保证 WebSocket 并发）
- `render.yaml` / `vercel.json` + `api/index.py` —— 其他平台的备用配置
  （注意：Vercel serverless 不支持长连接，实时聊天请用 Railway 这类常驻服务）

## 环境变量

```
TIDB_HOST=gateway01.ap-southeast-1.prod.aws.tidbcloud.com
TIDB_PORT=4000
TIDB_USER=xxxxxx.root
TIDB_PASSWORD=在 TiDB 控制台 Connect 里生成
TIDB_DB_NAME=test
CA_PATH=/etc/ssl/certs/ca-certificates.crt
```

密码只放在部署平台的环境变量里，不要写进代码或提交到 Git。

也可以改用本地 SQLite（设了就优先于 TiDB，Altare 沙箱迁移后用这个）：

```
CHAT_DB_PATH=/root/services/data/chat.db
```

迁移导出：`GET /api/export` 带 `X-Export-Token` 头返回三表全量 JSON
（仓库里只有 token 的 SHA-256 哈希，明文只存本地 600 权限文件）；
导入：`python3 scripts/import_to_sqlite.py export.json chat.db`。

## 本地运行

```bash
pip install -r requirements.txt
python app.py          # 打开 http://127.0.0.1:5000
```

不设环境变量也能跑（内存演示模式，重启消息清空）。

## 部署

代码推到 GitHub 后 Railway 会自动部署。启动命令：

```bash
gunicorn -k gthread --threads 100 -w 1 app:app --bind 0.0.0.0:$PORT
```

## 免费额度提醒

- Railway 新账号 30 天 / $5 试用，之后切 Free 计划（每月 $5 额度、
  不用绑卡），服务闲置会休眠，首次打开要等唤醒。
- TiDB Starter 消费限额保持 $0 就不会扣费。
