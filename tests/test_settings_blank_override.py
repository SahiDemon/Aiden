from src.utils import config


def test_blank_saved_value_does_not_erase_env_value():
    base = {"app": {"cloudflare_tunnel_token": "real-token", "user_name": "Sahi"}}
    saved = {"app": {"cloudflare_tunnel_token": "", "user_name": ""}}
    kept = config._without_blanking(base, saved)
    assert "cloudflare_tunnel_token" not in kept["app"]
    assert "user_name" not in kept["app"]


def test_non_blank_saved_value_still_overrides():
    base = {"app": {"user_name": "Sahi"}}
    kept = config._without_blanking(base, {"app": {"user_name": "Boss"}})
    assert kept == {"app": {"user_name": "Boss"}}


def test_blank_saved_value_kept_when_env_has_nothing():
    kept = config._without_blanking({"app": {"x": ""}}, {"app": {"x": ""}})
    assert kept == {"app": {"x": ""}}
