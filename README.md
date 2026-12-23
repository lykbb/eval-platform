# AI 评测平台（一期）

给公司内部用的轻量评测平台，被测对象是 AI 和 Agent 产品。一个 Docker 容器就能跑，不用另装数据库。

- **评测集**：上传 Excel / CSV / JSON，在线查看、搜索、修改，存成固定版本，随时下载或恢复。
- **评测报告**：上传写好的报告存档，按产品和结论查找。PDF、Word、Excel、网页、Markdown、图片能直接在线看。
- **打通内部服务**：公司 AD 登录、飞书登录、飞书群通知，另外留了接口给其他系统取评测集、传报告。

跑评测、评估器、智能生成评测集都不在一期范围。

## 先在自己电脑上看看

装好 Docker 后：

```bash
cp .env.example .env            # 打开 .env，填 ADMIN_PASSWORD，把 PUBLIC_URL 改成 http://localhost:8000
docker compose up -d --build
```

浏览器打开 http://localhost:8000 ，用 `admin` 和刚填的密码登录。

## 部署到公司服务器

要求：Linux，装好 [Docker](https://docs.docker.com/engine/install/ubuntu/) 20.10.10 以上版本和 compose 插件（`docker compose version` 能显示版本号），1 核 1 GB 内存够用。

1. 把整个代码文件夹拷到服务器，比如 `/opt/eval-platform`。
2. 复制并修改配置：`cp .env.example .env`。先填 `PUBLIC_URL`（大家访问平台的地址）和 `ADMIN_PASSWORD`，AD 和飞书可以后面再填。
3. 启动，两种情况选一种：
   - **服务器能连外网**：`docker compose up -d --build`
   - **服务器连不了外网**：先把镜像包拷过去，再启动，不用构建：

     ```bash
     docker load -i eval-platform-0.1.0-linux-amd64.tar.gz
     docker compose up -d
     ```

4. 用管理员登录，打开「设置 → 集成检查」，看每一项通不通。命令行也能查：`docker compose exec app python -m app.check`

能连外网但下载很慢时，在 `.env` 里填 `BASE_IMAGE` 和 `PIP_INDEX_URL`，换成公司或国内的源。镜像包是给 x86 服务器用的，ARM 服务器（鲲鹏、飞腾等）请在 ARM 机器上执行 `docker compose build`。

## 接公司 AD

找 IT 要三样东西，填进 `.env`，再运行 `docker compose up -d`：

| 配置 | 填什么 | 例子 |
|---|---|---|
| `AD_SERVER` | 域控地址，要完整主机名，多台用逗号隔开 | `ldaps://dc01.corp.example.com:636` |
| `AD_DOMAIN` | 域名 | `corp.example.com` |
| `AD_CA_FILE` | 公司根证书。用 `sudo cp` 放进 `data` 目录，填容器里的路径 | `/data/company-ca.pem` |

- 不需要服务账号，平台也不保存域密码。
- 同事第一次登录会自动建账号。要让谁当管理员，写进 `ADMIN_USERS`，或者在「设置 → 用户」里改。
- 只想让一部分人用，就建一个 AD 组，把组的完整 DN 填进 `AD_GROUP_DN`，嵌套的子组也算。
- 填完到「集成检查」点「用域账号试登录」。连不上时会写明原因：证书不受信任、端口没开、域名解析不了等等。
- 服务器能解析域控主机名、容器里却不行时，把 `docker-compose.yml` 里的 `extra_hosts` 打开写死 IP。

## 接飞书

**群通知**（不用审批，建议先做这个）

1. 飞书群 → 设置 → 群机器人 → 添加机器人 → 自定义机器人，复制 webhook 地址，填进 `FEISHU_WEBHOOK_URL`。
2. 安全设置建议选「签名校验」，把密钥填进 `FEISHU_WEBHOOK_SECRET`。
3. 重启后到「集成检查」点「发测试消息」。

之后上传报告、存评测集版本时可以勾选「通知飞书群」。

**飞书登录**（需要飞书管理员审批应用）

1. 在 [飞书开放平台](https://open.feishu.cn/app) 创建企业自建应用，把 App ID 和 App Secret 填进 `FEISHU_APP_ID`、`FEISHU_APP_SECRET`。
2. 应用后台「安全设置 → 重定向 URL」加上 `平台地址/login/feishu/callback`，要和 `PUBLIC_URL` 完全对应。
3. 发布应用，可用范围选要用平台的人。登录页就会出现「用飞书登录」。
4. 想从飞书工作台直接打开，就给应用加上「网页应用」能力，主页填 `平台地址/login/feishu`。

服务器要能访问 `open.feishu.cn` 的 443 端口。必须走代理的话填 `HTTPS_PROXY`。

AD 和飞书建议只开一种。两种都开时，同一个人用两种方式登录会是两个账号。

## 给其他系统用的接口

在「设置 → 接口令牌」建一个令牌，每个系统单独一个。

```bash
# 上传报告，files 可以写多个。dataset 写「评测集编号:版本号」
curl 平台地址/api/v1/reports -H "Authorization: Bearer 令牌" \
  -F files=@report.pdf -F title="智能客服 2.3 上线前评测" -F product="智能客服" \
  -F product_version="2.3.0" -F dataset="1:2" -F conclusion=pass

# 取评测集样本，默认最新版本
curl 平台地址/api/v1/datasets/1/items?version=2 -H "Authorization: Bearer 令牌"
```

| 接口 | 用途 |
|---|---|
| `GET /api/v1/datasets` | 评测集列表，可加 `?product=产品名` |
| `GET /api/v1/datasets/{编号}/items` | 取样本，`?version=0` 是还没存版本的当前数据 |
| `POST /api/v1/reports` | 上传报告 |
| `GET /api/v1/reports`、`GET /api/v1/reports/{编号}` | 查报告信息 |

`conclusion` 可以是 `pass` 通过、`conditional` 有条件通过、`fail` 不通过、`none` 未下结论。完整定义在 `/api/openapi.json`，能导入 Apifox 或 Postman。

## 日常维护

都在代码目录里运行：

| 要做什么 | 命令 |
|---|---|
| 改了 `.env` 之后生效 | `docker compose up -d` |
| 更新代码之后生效 | `docker compose up -d --build` |
| 看日志 | `docker compose logs -f --tail 100` |
| 备份 | `docker compose stop; sudo tar czf backup.tar.gz data .env; docker compose start` |
| 恢复 | `docker compose stop`，把现在的 `data` 改个名字留底，`sudo tar xzf backup.tar.gz`，再 `docker compose start` |
| 忘了管理员密码 | 改 `.env` 里的 `ADMIN_PASSWORD`，再运行 `docker compose up -d` |

所有数据都在 `data` 目录：`eval.db` 是数据库，`files` 是上传的文件。这个目录归容器里的用户，在服务器上动它要加 `sudo`。`.env` 里有密码，不要传到 GitHub（已经忽略）。

**开 HTTPS**：在前面加一层 nginx，`PUBLIC_URL` 改成 `https://` 开头的地址。

```nginx
server {
    listen 443 ssl;
    server_name eval.corp.example.com;
    ssl_certificate     /etc/nginx/certs/eval.crt;
    ssl_certificate_key /etc/nginx/certs/eval.key;
    client_max_body_size 210m;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
    }
}
```

**登录后又跳回登录页**：多半是 `PUBLIC_URL` 写了 `https://`，但实际用 `http://` 打开。两边改成一致。

## 权限

登录后都能看、能新建、能改评测集里的样本。删除评测集，以及修改和删除报告，只有创建人和管理员可以。设置页只有管理员能进。

## 代码在哪改

后端是 Python（FastAPI），页面是服务端模板，没有前端构建步骤，改完重启就能看到。

| 文件 | 内容 |
|---|---|
| `app/config.py` | 所有配置项 |
| `app/db.py` | 数据表。加了新字段，启动时会自动补到数据库里 |
| `app/ad.py`、`app/feishu.py` | 对接 AD、飞书。要换成别的登录方式，照着加一个文件 |
| `app/auth.py` | 登录、权限、接口令牌 |
| `app/fields.py` | 评测集模板和字段中文名 |
| `app/routes/` | 每个页面和接口的处理逻辑 |
| `app/templates/`、`app/static/` | 页面、样式。左边导航在 `base.html` 最上面改 |

不用 Docker、直接在本机改代码：

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload     # 配置同样读 .env，数据放在 data 目录
pytest                            # 自动化测试
```

以后数据量大了要换 PostgreSQL：`requirements.txt` 加一行 `psycopg[binary]`，`.env` 里填 `DATABASE_URL=postgresql+psycopg://用户:密码@地址/库名`，代码不用改。
