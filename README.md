# Python + MySQL 留言板示例

一个最小可用的 Flask 留言板：网页跑在 Render 免费服务上，留言存进
TiDB Cloud Starter（MySQL 兼容）免费数据库。两个服务都放在新加坡区域。

## 文件说明

- `app.py` —— Flask 程序。数据库连接信息全部从环境变量读取，
  代码里不写任何密码。没配置环境变量时自动进入演示模式
  （留言只存内存），方便先看页面长什么样。
- `requirements.txt` —— Flask、gunicorn、PyMySQL。
- `render.yaml` —— Render Blueprint，一键创建新加坡区域的免费
  Python Web Service，并声明需要填写的环境变量。
- `.env.example` —— 本地运行时的环境变量模板。

## 第一步：在 TiDB 生成数据库密码，拿到连接信息

1. 打开 [TiDB Cloud](https://tidbcloud.com)，进入实例 `python-mysql`。
2. 点右上角 **Connect**。
3. Connection Type 选 `Public`，Connect With 选 `PyMySQL`
   （或 General），记下 host、port（4000）、user。
4. 如果还没设过密码，点 **Generate Password** 生成一个，
   当场复制保存好。**不要把这个密码发到聊天里，也不要写进代码或提交到 Git。**

## 第二步：把代码放到 GitHub

Render 需要从 Git 仓库部署代码：

1. 在 GitHub 新建一个仓库（公开或私有都可以）。
2. 把本目录的全部文件上传到仓库根目录
   （`app.py`、`requirements.txt`、`render.yaml` 等）。
   `.env` 已被 `.gitignore` 忽略，不要上传真实密码。

## 第三步：在 Render 部署

方式 A（推荐，用 Blueprint）：

1. 打开 [Render Dashboard](https://dashboard.render.com)，
   点 **New → Blueprint**，选择刚才的仓库。
2. Render 会读取 `render.yaml`，创建一个新加坡区域的免费
   Web Service，并让你填写 `TIDB_HOST`、`TIDB_USER`、
   `TIDB_PASSWORD` 三个环境变量（其余已在文件里写好）。
3. 点 Apply，等待构建完成，打开生成的 `onrender.com` 地址。

方式 B（手动建 Web Service）：

- Region: Singapore
- Runtime: Python 3
- Build Command: `pip install -r requirements.txt`
- Start Command: `gunicorn app:app --bind 0.0.0.0:$PORT`
- Instance Type: Free
- 环境变量：`TIDB_HOST`、`TIDB_PORT=4000`、`TIDB_USER`、
  `TIDB_PASSWORD`、`TIDB_DB_NAME=test`、
  `CA_PATH=/etc/ssl/certs/ca-certificates.crt`

部署成功后打开页面，顶部会显示「已连接 TiDB 数据库」。
也可以访问 `/healthz` 检查数据库连接状态。

## 本地运行（可选）

```bash
pip install -r requirements.txt
cp .env.example .env   # 改成你的 TiDB 连接信息
set -a; source .env; set +a
python app.py          # 打开 http://127.0.0.1:5000
```

不设环境变量直接 `python app.py` 也能跑，只是演示模式。

## 免费版注意事项

- Render 免费 Web Service 15 分钟没访问会休眠，
  下一次打开大约要等一分钟唤醒。
- TiDB Starter 消费限额保持 $0 就不会扣费；
  超出免费额度时服务会被限流/暂停，而不是自动收费。
- TiDB 是 MySQL 兼容数据库，不是原版 MySQL；
  常用 SQL、PyMySQL 驱动都能正常用，
  存储过程、触发器等高级特性要先实测。
