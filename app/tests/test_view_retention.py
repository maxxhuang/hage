"""Toad views kept under count and memory pressure (#563, #743): what the bridge owns, and what goes."""

from __future__ import annotations

from hage.web.retention import (
    Usage,
    app_usage_of,
    memory_limit_mb,
    pressure,
    ram_limit_mb,
    usage_of,
)
from hage.web.spare import refill_room

# `ps -A -o pid=,ppid=,pgid=,rss=,command=`, as macOS prints it for two hage views of one
# session and one of another; group 300 is a Toad this bridge did not start.
TABLE = """\
  100     1   100  74000 toad acp --serve
  101   100   100  98000 toad
  102   101   100  32000 /usr/bin/python3 -m hage --home /h acp-proxy s_a
  103   100   100 250000 toad
  104   103   100  30000 /usr/bin/python3 -m hage --home /h acp-proxy s_a
  105   103   100   2000 /bin/sh -c ls
  200     1   200  70000 toad acp --serve
  201   200   200 120000 toad
  202   201   200  31000 /usr/bin/python3 -m hage --home /h acp-proxy s_b
  300     1   300  80000 toad acp --serve
  301   300   300 240000 toad
"""


def test_the_bridge_counts_its_own_toad_server_apps_and_proxies_apart():
    got = usage_of(TABLE, {100: ("s_a", 2), 200: ("s_b", 1)})
    assert got == {
        "s_a": Usage(server=74000, apps=350000, proxies=62000, app_count=2, views=2),
        "s_b": Usage(server=70000, apps=120000, proxies=31000, app_count=1, views=1),
    }


def test_a_group_that_has_ended_has_no_usage():
    assert usage_of(TABLE, {400: ("s_c", 0)}) == {}


def app_usage(app: int, views: int = 1, server: int = 50_000) -> Usage:
    return Usage(server=server, apps=app * views, proxies=0, app_count=views, views=views)


def test_under_the_limit_no_view_goes():
    views = [("a1", "a", 3.0), ("b1", "b", 1.0)]
    usage = {"a": app_usage(100_000), "b": app_usage(100_000)}
    assert pressure(views, {"a1"}, usage, limit=400_000) == []


def test_over_the_limit_the_least_recently_used_hidden_views_go_until_it_is_under():
    views = [("a1", "a", 9.0), ("b1", "b", 1.0), ("c1", "c", 2.0), ("d1", "d", 3.0)]
    usage = {s: app_usage(100_000) for s in "abcd"}
    # 4 × 150 MB = 600 MB; b and c free 300 MB, so 300 MB stays.
    assert pressure(views, {"a1"}, usage, limit=350_000) == ["b1", "c1"]


def test_a_view_on_show_in_any_tab_stays_even_when_the_limit_cannot_be_met():
    views = [("a1", "a", 1.0), ("b1", "b", 2.0), ("c1", "c", 0.5)]
    usage = {s: app_usage(400_000) for s in "abc"}
    assert pressure(views, {"a1", "c1"}, usage, limit=100_000) == ["b1"]


def test_a_second_view_of_a_session_frees_only_its_app_while_the_server_is_shared():
    views = [("s1", "s", 9.0), ("s2", "s", 1.0), ("c1", "c", 2.0)]
    usage = {"s": app_usage(100_000, views=2), "c": app_usage(100_000)}
    # s: 50 server + 200 apps; c: 150. Total 400 MB. Ending s2 frees 100 MB and leaves
    # 300 MB, which is under 320 MB, so c1 stays.
    assert pressure(views, {"s1"}, usage, limit=320_000) == ["s2"]


def test_a_server_waiting_out_its_idle_grace_is_not_pressure():
    views = [("a1", "a", 9.0), ("b1", "b", 1.0)]
    usage = {"a": app_usage(100_000), "b": app_usage(100_000), "gone": app_usage(900_000, 0)}
    # Without `gone`: 300 MB, so ending b1 (100 MB app + 50 MB server) meets 250 MB.
    assert pressure(views, {"a1"}, usage, limit=250_000) == ["b1"]


def test_a_refill_starts_a_view_only_into_a_free_kept_slot_under_the_memory_limit():
    assert refill_room(kept=4, keep=5, used_kib=100, limit_kib=1000)
    assert not refill_room(kept=5, keep=5, used_kib=100, limit_kib=1000)
    assert not refill_room(kept=4, keep=5, used_kib=1000, limit_kib=1000)


GIB = 1024**3


def test_the_default_limit_is_a_tenth_of_ram_between_one_and_four_gib():
    assert ram_limit_mb(8 * GIB) == 1024
    assert ram_limit_mb(16 * GIB) == 1638
    assert ram_limit_mb(48 * GIB) == 4096


def test_the_env_then_the_setting_then_ram_sets_the_limit():
    ram = 16 * GIB
    assert memory_limit_mb(ram, env="600", setting="900") == 600
    assert memory_limit_mb(ram, env="", setting="900") == 900
    assert memory_limit_mb(ram, env="", setting="") == 1638
    assert memory_limit_mb(ram, env="0", setting="900") == 900
    assert memory_limit_mb(ram, env="many", setting="") == 1638


def test_each_app_counts_its_own_processes_with_its_proxy():
    got = app_usage_of(TABLE, {100: ("s_a", 2), 200: ("s_b", 1)})
    assert got == {101: 130000, 103: 282000, 201: 151000}
