from pydantic_settings import BaseSettings
from pydantic import Field
from functools import lru_cache
from pathlib import Path

# .env lives at the project root (one level above backend/)
_ENV_FILE = Path(__file__).resolve().parent.parent.parent / ".env"


class Settings(BaseSettings):
    # Database
    db_driver: str = Field(default="mysql+mysqlconnector")
    db_user: str
    db_password: str
    db_host: str
    db_port: int = Field(default=3306)
    db_name: str

    # Redis
    redis_host: str = Field(default="localhost")
    redis_port: int = Field(default=6379)
    redis_password: str = Field(default="")

    # Application
    app_env: str = Field(default="development")
    secret_key: str = Field(default="change-this-secret")
    # Signs the session cookie (HS256). At least 32 characters, from the
    # environment — services/jwt_auth refuses to start in production on a
    # missing or placeholder value, because a guessable signing key means
    # anybody can mint a cookie for any employee ID. Falls back to secret_key
    # when that has been set to something real.
    jwt_secret: str = Field(default="")
    allowed_origins: str = Field(default="http://localhost:3000")

    # MineHub platform database (PostgreSQL).
    # The MySQL above stays a read-only SOURCE; everything the platform owns
    # lives here. Optional so the dashboard still starts if it is not configured.
    pg_host:     str = Field(default="")
    pg_port:     int = Field(default=5432)
    pg_database: str = Field(default="")
    pg_user:     str = Field(default="")
    pg_password: str = Field(default="")
    pg_schema:   str = Field(default="minehub")
    # How much encryption to insist on. libpq's own default is "prefer", which
    # uses TLS when the server offers it and plaintext when it does not — so a
    # server that quietly stops offering TLS is never noticed. Set "require"
    # once the server actually has ssl = on, and a silent downgrade becomes a
    # refused connection instead.
    pg_sslmode:  str = Field(default="prefer")

    # Where to try if the first address does not answer.
    #
    # This machine reaches the platform database two different ways depending on
    # which network it is on, and neither works from the other. On the office
    # wifi the server is directly reachable on the LAN. Over the VPN it is not:
    # the server sees us as a foreign address, pg_hba there insists on an
    # encrypted connection, and the server offers no TLS — so the VPN route runs
    # through an SSH tunnel on localhost instead.
    #
    # Rather than making somebody edit .env every time they undock, both
    # addresses are configured and whichever answers is used. A developer
    # changing network should not have to know any of the above.
    pg_fallback_host: str = Field(default="")
    pg_fallback_port: int = Field(default=5432)

    # Face-recognition attendance (SmartFace, MSSQL). A read-only source, like
    # the MySQL above: the mine's attendance system owns these punches and this
    # platform only reads them. Blank host means the integration is off, and the
    # screens say so rather than failing.
    frs_host:     str = Field(default="")
    frs_port:     int = Field(default=1433)
    frs_database: str = Field(default="SmartFace")
    frs_user:     str = Field(default="")
    frs_password: str = Field(default="")

    # ── THE AI GATEWAY (LiteLLM) ────────────────────────────────────────────
    # Every language-model call the dashboard makes goes through the company's
    # LiteLLM proxy on 80.9.2.70:4000. We hold a virtual key; the real OpenAI
    # and Anthropic keys never leave the gateway's vault, and spend is metered
    # against the team's monthly budget.
    #
    # This REPLACES the on-premise BAL-AI (Qwen) deployment, which replaced an
    # earlier LiteLLM key that had no model behind it. That empty key is what
    # produced the long-running 502: valid key, reachable host, and every model
    # name rejected. The key configured now was checked against the live
    # gateway on 22 December 2026 and lists exactly one model.
    #
    # ONE DIFFERENCE MATTERS MORE THAN THE REST. BAL-AI aliased an unknown
    # model id to qwen3-32b, so a typo still produced an answer. LiteLLM does
    # not: a name outside the key's allow-list is a 401 or 404 and the panel
    # shows nothing. Get litellm_model exactly right. services/llm.py says how
    # to ask the gateway what the key may call.
    #
    # base_url carries NO /v1 — services/llm.py appends it.
    litellm_base_url: str = Field(default="http://80.9.2.70:4000")
    litellm_api_key:  str = Field(default="")
    litellm_model:    str = Field(default="gpt-6-luna-prod")

    # Web search for the training-topic generator. Off unless a key is set,
    # and deliberately so: a search sends the query out of the estate, while
    # the gateway call stays on the company network. See services/websearch.py
    # for what is and is not sent.
    search_provider: str = Field(default="tavily")   # tavily | brave
    search_api_key:  str = Field(default="")

    # ── OUTBOUND MAIL ───────────────────────────────────────────────────────
    # The SMTP block has been sitting in .env since before anything read it.
    # These names match it exactly, so the scheduled Executive Summary posts
    # itself through the account the company already has rather than a second
    # one nobody is watching.
    #
    # Everything defaults to empty, and services/mailer.py refuses to send on
    # an unconfigured host instead of raising deep inside a scheduled job
    # where the only symptom is a mail that never came.
    smtp_host: str = Field(default="")
    smtp_port: int = Field(default=587)
    smtp_secure: str = Field(default="starttls")      # starttls | ssl | none
    smtp_user: str = Field(default="")
    smtp_pass: str = Field(default="")
    email_from_name:    str = Field(default="Kaliapani Mines Dashboard")
    email_from_address: str = Field(default="")

    # WHO MAY BE MAILED A REPORT. The exported Executive Summary carries
    # production, cost and revenue figures, and once it leaves the dashboard
    # no permission check follows it. A recipient address must end in one of
    # these domains, so a mistyped or malicious entry cannot post the mine's
    # figures to an outside mailbox.
    #
    # Comma-separated, matched case-insensitively on the domain only. Empty
    # means the service refuses EVERY address rather than allowing every one:
    # an unset allowlist is a missing decision, not permission.
    report_email_domains: str = Field(default="balasorealloys.com")

    # Where the renderer opens the dashboard. Its OWN address, reached over the
    # compose network -- never a URL a caller supplies. A scheduler that
    # fetches whatever address it is handed is an SSRF engine pointed at the
    # inside of the network.
    report_dashboard_url: str = Field(default="http://localhost:3333")

    # Whose permissions the render runs with. Empty means "the person who last
    # saved the schedule", which is the safer default: the mail can then never
    # contain more than that person could see on their own screen. Set this
    # only if the mine would rather name a service account.
    report_bot_emp_id: str = Field(default="")

    # How often the reporter wakes to see whether the send time has arrived.
    # Sixty seconds is fine: the window is a minute wide and a missed minute is
    # recovered by the catch-up below, not by polling harder.
    report_tick_seconds: int = Field(default=60)

    class Config:
        env_file = str(_ENV_FILE)
        env_file_encoding = "utf-8"
        case_sensitive = False
        extra = "ignore"        # silently skip FRONTEND_PORT, BACKEND_PORT, etc.

    @property
    def database_url(self) -> str:
        # Using URL.create avoids issues with special chars (@ # %) in password
        from sqlalchemy.engine import URL
        return URL.create(
            drivername=self.db_driver,
            username=self.db_user,
            password=self.db_password,
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )

    @property
    def minehub_enabled(self) -> bool:
        return bool(self.pg_host and self.pg_database and self.pg_user)

    def minehub_url_for(self, host: str, port: int):
        from sqlalchemy.engine import URL
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.pg_user,
            password=self.pg_password,
            host=host,
            port=port,
            database=self.pg_database,
            query={"sslmode": self.pg_sslmode},
        )

    @property
    def minehub_url(self):
        return self.minehub_url_for(self.pg_host, self.pg_port)

    @property
    def minehub_fallback_url(self):
        """The second address to try, or None when only one is configured."""
        if not self.pg_fallback_host:
            return None
        if (self.pg_fallback_host, self.pg_fallback_port) == (self.pg_host, self.pg_port):
            return None
        return self.minehub_url_for(self.pg_fallback_host, self.pg_fallback_port)

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",")]


@lru_cache()
def get_settings() -> Settings:
    return Settings()
