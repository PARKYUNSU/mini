from datetime import date

import pytest

from apps.church_lyrics.roster import assign, sundays, table, target_month

pytestmark = pytest.mark.unit

ELIG = {"DP": ["김가가", "김나나", "김다다"], "CP": ["이라라", "이마마"], "AD": ["박바바", "김다다", "박사사"], "TD": ["최아아"]}


def test_sundays_of_month():
    assert sundays(2027, 1) == [date(2027, 1, d) for d in (3, 10, 17, 24, 31)]


def test_target_month_only_in_week_after_last_sunday():
    assert target_month(date(2026, 12, 27)) == (2027, 1)  # 마지막 주일 당일
    assert target_month(date(2026, 12, 31)) == (2027, 1)  # 그 주 목요일
    assert target_month(date(2027, 1, 31)) == (2027, 2)
    assert target_month(date(2027, 2, 4)) == (2027, 2)    # 마지막 주일이 31일이면 목요일은 다음 달
    assert target_month(date(2026, 12, 20)) is None
    assert target_month(date(2026, 12, 24)) is None


def test_assign_respects_unavailable_fixed_and_one_role_per_day():
    days = sundays(2027, 1)
    out = assign(days, {days[0]: {"이라라", "김다다"}}, ELIG, {days[1]: {"CP": "이라라"}})
    assert out[days[0]]["CP"] == "이마마"
    assert "김다다" not in out[days[0]].values()
    assert out[days[1]]["CP"] == "이라라"  # 사람이 적어 둔 칸은 그대로
    for slots in out.values():
        names = [n for n in slots.values() if n]
        assert len(names) == len(set(names))


def test_assign_spreads_turns_and_leaves_gap_when_nobody():
    days = sundays(2027, 1)
    out = assign(days, {days[2]: {"최아아"}}, ELIG)
    cp = [out[d]["CP"] for d in days]
    assert cp.count("이라라") in (2, 3) and cp.count("이마마") in (2, 3)
    assert out[days[2]]["TD"] is None


def test_assign_uses_last_month_counts():
    days = sundays(2027, 1)[:1]
    assert assign(days, {}, ELIG, history={"이라라": 3})[days[0]]["CP"] == "이마마"


def test_table_short_names_and_gap():
    d = date(2027, 1, 3)
    assert table([d], {d: {"DP": "김가가", "CP": None, "AD": "박바바", "TD": "최아아"}}).splitlines()[1] == \
        "01/03  가가  ⚠️빈칸  바바  아아"


def test_grid_short_names_dash_and_blank(monkeypatch):
    from apps.church_lyrics import roster

    def sel(name):
        return {"type": "select", "select": {"name": name} if name else None}

    page = {"properties": {"DP 카메라": sel("안다은"), "CP 자막": sel(None), "AD 음향": sel("주환"), "TD 서브": sel("-")}}
    monkeypatch.setattr(roster, "rows", lambda y, m: {date(2026, 12, 6): page})
    assert roster.grid(2026, 12) == [["Schedule", "DP", "CP", "AD", "TD"], ["12/06", "다은", "", "주환", "-"]]


def test_row_bold_head_and_grays_dash():
    from apps.church_lyrics.roster import _row, _same

    head = _row(0, ["Schedule", "DP"])["table_row"]["cells"]
    assert head[1][0]["annotations"] == {"bold": True}
    body = _row(1, ["12/06", "다은", "", "주환", "-"])["table_row"]["cells"]
    assert body[2] == [] and body[4][0]["annotations"] == {"color": "gray"}
    got = [[{"plain_text": c[0]["text"]["content"], "annotations": c[0]["annotations"]}] if c else [] for c in body]
    assert _same(got, 1, ["12/06", "다은", "", "주환", "-"])  # 노션이 돌려주는 꼴
    assert not _same([[{"plain_text": "-", "annotations": {"color": "default"}}]], 1, ["-"])  # 색만 달라도 다시 씀
    assert not _same([[{"plain_text": "DP", "annotations": {"bold": False}}]], 0, ["DP"])


def test_table_md_colors_columns():
    from apps.church_lyrics.roster import table_md

    md = table_md([["Schedule", "DP", "CP", "AD", "TD"], ["12/06", "다은", "", "주환", "-"]])
    assert '<colgroup><col /><col color="blue_bg" /><col color="green_bg" />' in md
    assert "<td><b>DP</b></td>" in md and '<td><span color="gray">-</span></td>' in md and "<td></td>" in md


def test_roster_sync_redraws_only_when_db_changed(monkeypatch, tmp_path):
    from datetime import datetime, timezone

    from apps.church_lyrics import jobs

    monkeypatch.setenv("NOTION_ROSTER_DB_ID", "db")
    monkeypatch.setattr(jobs, "ROSTER_STAMP", tmp_path / "stamp.txt")
    edited = ["2026-12-02T14:00:00.000Z"]
    monkeypatch.setattr(jobs.notion, "query", lambda *a, **k: [{"last_edited_time": edited[0]}])
    drawn = []
    monkeypatch.setattr(jobs, "show_roster", lambda pages=None: drawn.append(1) or 0)
    later = datetime(2026, 12, 2, 14, 10, tzinfo=timezone.utc)
    jobs.roster_sync_job(later)
    jobs.roster_sync_job(later)  # 안 바뀜 → 다시 안 그림
    assert len(drawn) == 1
    jobs.roster_sync_job(datetime(2026, 12, 2, 14, 2, tzinfo=timezone.utc))  # 같은 분에 또 고쳤을 수 있음
    assert len(drawn) == 2
    edited[0] = "2026-12-02T14:05:00.000Z"
    jobs.roster_sync_job(later)
    assert len(drawn) == 3
