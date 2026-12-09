from dataclasses import dataclass, field


@dataclass
class LanguageInfo:
    name: str
    file_count: int
    percentage: float


@dataclass
class FrameworkInfo:
    name: str
    version: str | None = None
    config_file: str | None = None


@dataclass
class ArchitectureInfo:
    pattern: str  # layered, ddd, clean, hexagonal, mvc, microservices, monorepo
    confidence: float
    indicators: list[str] = field(default_factory=list)
    #: Every candidate pattern the detector scored, not just the winner. Local
    #: analysis uses it as layer candidates; the review path ignores it.
    all_scores: dict[str, float] = field(default_factory=dict)


@dataclass
class DatabaseInfo:
    type: str | None = None  # postgresql, mysql, sqlite, mongodb, redis
    orm: str | None = None  # sqlalchemy, prisma, typeorm, drizzle, mongoose
    indicators: list[str] = field(default_factory=list)


@dataclass
class PackageManagerInfo:
    name: str | None = None  # npm, yarn, pnpm, pip, poetry, cargo, go mod
    lock_file: str | None = None
    config_file: str | None = None


@dataclass
class CIInfo:
    provider: str | None = None  # github_actions, gitlab_ci, circleci, jenkins
    config_file: str | None = None
    workflows: list[str] = field(default_factory=list)


@dataclass
class BuildInfo:
    tools: list[str] = field(
        default_factory=list
    )  # webpack, vite, esbuild, gradle, maven
    dockerfile: bool = False
    docker_compose: bool = False


@dataclass
class SecurityInfo:
    auth_patterns: list[str] = field(default_factory=list)  # jwt, session, oauth, basic
    has_cors: bool = False
    has_rate_limiting: bool = False
    has_https_redirect: bool = False


@dataclass
class TestingInfo:
    framework: str | None = None  # jest, pytest, go test, vitest, mocha
    has_tests: bool = False
    test_count: int = 0
    test_directories: list[str] = field(default_factory=list)


@dataclass
class IntelligenceResult:
    languages: list[LanguageInfo] = field(default_factory=list)
    frameworks: list[FrameworkInfo] = field(default_factory=list)
    architecture: ArchitectureInfo | None = None
    database: DatabaseInfo | None = None
    package_manager: PackageManagerInfo | None = None
    testing: TestingInfo | None = None
    build: BuildInfo | None = None
    ci: CIInfo | None = None
    security: SecurityInfo | None = None
    secrets: list[dict] = field(default_factory=list)
    repo_type: str = "standard"  # monorepo, microservices, standard
    cloud_provider: str | None = None  # aws, gcp, azure, vercel, netlify
    caching: str | None = None  # redis, memcached, none
    queues: str | None = None  # rabbitmq, sqs, celery, bull
    confidence: float = 0.0

    # --- additive: detector output that used to be discarded -------------
    # Every field below is populated only from a detector's own result; nothing
    # is inferred or fabricated.
    language_total_files: int = 0
    language_count: int = 0
    databases: list[str] = field(default_factory=list)
    orms: list[str] = field(default_factory=list)
    ci_providers: list[str] = field(default_factory=list)
    ci_config_files: list[str] = field(default_factory=list)
    cloud_providers: list[str] = field(default_factory=list)
    caching_providers: list[str] = field(default_factory=list)
    queue_providers: list[str] = field(default_factory=list)
    #: Counts reported by the secret detector (``findings_count`` etc.).
    secret_stats: dict[str, int] = field(default_factory=dict)
    #: name -> {success, confidence, error_type}. Errors are type names only.
    detector_status: dict[str, dict] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "languages": [
                {"name": l.name, "file_count": l.file_count, "percentage": l.percentage}
                for l in self.languages
            ],
            "frameworks": [
                {"name": f.name, "version": f.version, "config_file": f.config_file}
                for f in self.frameworks
            ],
            "architecture": (
                {
                    "pattern": self.architecture.pattern,
                    "confidence": self.architecture.confidence,
                    "indicators": self.architecture.indicators,
                    "all_scores": dict(self.architecture.all_scores or {}),
                }
                if self.architecture
                else None
            ),
            "database": (
                {
                    "type": self.database.type,
                    "orm": self.database.orm,
                    "indicators": self.database.indicators,
                }
                if self.database
                else None
            ),
            "package_manager": (
                {
                    "name": self.package_manager.name,
                    "lock_file": self.package_manager.lock_file,
                    "config_file": self.package_manager.config_file,
                }
                if self.package_manager
                else None
            ),
            "testing": (
                {
                    "framework": self.testing.framework,
                    "has_tests": self.testing.has_tests,
                    "test_count": self.testing.test_count,
                    "test_directories": list(self.testing.test_directories or []),
                }
                if self.testing
                else None
            ),
            "build": (
                {
                    "tools": self.build.tools,
                    "dockerfile": self.build.dockerfile,
                    "docker_compose": self.build.docker_compose,
                }
                if self.build
                else None
            ),
            "ci": (
                {
                    "provider": self.ci.provider,
                    "config_file": self.ci.config_file,
                    "workflows": list(self.ci.workflows or []),
                }
                if self.ci
                else None
            ),
            "security": (
                {
                    "auth_patterns": self.security.auth_patterns,
                    "has_cors": self.security.has_cors,
                    "has_rate_limiting": self.security.has_rate_limiting,
                    "has_https_redirect": self.security.has_https_redirect,
                }
                if self.security
                else None
            ),
            "secrets": list(self.secrets or []),
            "repo_type": self.repo_type,
            "cloud_provider": self.cloud_provider,
            "caching": self.caching,
            "queues": self.queues,
            "confidence": self.confidence,
            "language_total_files": self.language_total_files,
            "language_count": self.language_count,
            "databases": list(self.databases or []),
            "orms": list(self.orms or []),
            "ci_providers": list(self.ci_providers or []),
            "ci_config_files": list(self.ci_config_files or []),
            "cloud_providers": list(self.cloud_providers or []),
            "caching_providers": list(self.caching_providers or []),
            "queue_providers": list(self.queue_providers or []),
            "secret_stats": dict(self.secret_stats or {}),
            "detector_status": dict(self.detector_status or {}),
        }
