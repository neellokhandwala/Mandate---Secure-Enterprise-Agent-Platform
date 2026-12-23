from mandate_common.settings import Settings


def test_db_urls_escape_passwords() -> None:
    s = Settings(app_db_password="p@ss:w/rd", postgres_host="db", postgres_port=5433, postgres_db="m")
    assert s.app_db_url == "postgresql+psycopg://mandate_app:p%40ss%3Aw%2Frd@db:5433/m"


def test_cors_origins_parsed_from_comma_list() -> None:
    s = Settings(cors_origins="http://a, http://b")
    assert s.cors_origin_list == ["http://a", "http://b"]
