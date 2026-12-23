"""读取配置。全部来自环境变量（部署时写在 .env 里），每一项的说明见 .env.example。"""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    # 平台
    app_name: str = "AI 评测平台"
    public_url: str = "http://localhost:8000"
    data_dir: Path = Path("data")
    database_url: str = ""
    max_upload_mb: int = 200
    session_hours: int = 24
    timezone: str = "Asia/Shanghai"

    # 本地管理员
    admin_username: str = "admin"
    admin_password: str = ""
    admin_users: str = ""

    # 公司 AD
    ad_server: str = ""
    ad_domain: str = ""
    ad_user_format: str = ""
    ad_base_dn: str = ""
    ad_group_dn: str = ""
    ad_ca_file: str = ""
    ad_verify_tls: bool = True

    # 飞书
    feishu_webhook_url: str = ""
    feishu_webhook_secret: str = ""
    feishu_app_id: str = ""
    feishu_app_secret: str = ""
    feishu_open_url: str = "https://open.feishu.cn"
    feishu_accounts_url: str = "https://accounts.feishu.cn"

    @property
    def base_url(self) -> str:
        return self.public_url.rstrip("/")

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"

    @property
    def feishu_login(self) -> bool:
        return bool(self.feishu_app_id and self.feishu_app_secret)


settings = Settings()
