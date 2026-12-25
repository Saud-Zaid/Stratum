# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for audit rules (R12, R13, R18, ADR-011, trap registry path, DEF deferrals, CLUB club rules); run after any change to audit.py or club_rules.py. Usage: audit-tests"""

def _U(s):
    """ASCII-escaped test data: the shipped sources hold no Arabic literal."""
    return s.encode("ascii").decode("unicode_escape")


from _vaultlib import VAULT, VOCABULARY_MISSING, ConnectionGuard, force_utf8_stdio, o200k_cached, parse

# Without the vocabulary the audit measures no tokens, and no program may try to fetch it (SHW-T15). The guard starts
# before the imports below, so it sees them too.
GUARD = None if o200k_cached() else ConnectionGuard()
import audit
try:
    import club_rules  # audit imports it lazily (T-02b), so the test imports it itself
except ImportError:   # a release does not ship the club rules
    club_rules = None

R = []


def ok(name, cond, got=""):
    R.append((name, bool(cond), got))


HAS_AR = bool(audit.locale_value("NORMALIZE", {}))   # the Arabic tables (and the mother's owner names) exist only in the mother vault


def aok(name, cond, got=""):
    """ok(), run only where the Arabic locale is present."""
    if HAS_AR:
        ok(name, cond, got)
    else:
        print(f"SKIP {name}: no Arabic locale in this tree")


def vok(name: str, cond: object, got: object = "") -> None:
    """ok(), run only where the tokenizer vocabulary is installed."""
    if GUARD:
        print(f"SKIP {name}: {VOCABULARY_MISSING}")
    else:
        ok(name, cond, got)


def rules(path, text, checks=("links", "adr")):
    ctx = audit.Ctx({"T.md": TARGET, path: text}, {"T.md": parse(TARGET), path: parse(text)})
    return sorted({f[1] for f in audit.findings_for(path, text, set(checks), 4000, ctx)})


TARGET = "# T\n\n## real\n"
BAD = _U(r"\u0646\u0635[[T]]\u0645\u0644\u0635\u0648\u0642\n[[T#missing]]\n[[T#a#b]]\n[[open without close\n")
SECTIONS = "\n".join(f"## s{i}\n\nx\n" for i in range(1, 7))
TOC = "\n".join(f"- [[#s{i}]]" for i in range(1, 7))
LINK_RULES = {"R12-missing", "R12-nested", "R13-glued", "R13-unbalanced", "R18-manual-toc"}


def note(body):
    return "# N\n\n" + body + "\n" + SECTIONS


# Positive control: every rule fires on plain prose, so a silent rule below means "skipped", not "broken".
ok("prose: all link rules fire", LINK_RULES <= set(rules("P.md", note(BAD + "\n" + TOC + "\n"))), rules("P.md", note(BAD + "\n" + TOC + "\n")))
fenced = note("```text\n" + BAD + TOC + "\n```\n")
ok("fenced code: no link rule fires", not LINK_RULES & set(rules("F.md", fenced)), rules("F.md", fenced))
indented = note("\n".join("    " + x for x in (BAD + TOC).split("\n")) + "\n")
ok("indented code: no link rule fires", not LINK_RULES & set(rules("I.md", indented)), rules("I.md", indented))

# ADR-011: retired system path, driven by the names that exist in the system folder today
old = f"see `Claude/scripts/audit.py` and Claude/traps/ and Claude/{audit.SYSTEM_DIR}\n"
ok("ADR-011 fires on Claude/<system name>", "ADR-011-oldpath" in rules("O.md", note(old)), rules("O.md", note(old)))
ok("ADR-011 fires inside code too", "ADR-011-oldpath" in rules("C.md", note("```\ncd Claude/scripts\n```\n")))
clean = "~/.config/Claude/claude_desktop_config.json · Claude/ alone · Claude/Desktop · AI-Agent/scripts\n"
ok("ADR-011 ignores non-vault Claude/ paths", "ADR-011-oldpath" not in rules("K.md", note(clean)), rules("K.md", note(clean)))
ok("ADR-011 skips 04-Archive/", "ADR-011-oldpath" not in rules("04-Archive/A.md", note(old)))
waived = "---\naudit_waive:\n  ADR-011-oldpath: test\n---\n" + note(old)
kept = audit.apply_waivers("W.md", parse(waived).fm, [f for f in audit.findings_for("W.md", waived, {"adr"}, 4000, audit.Ctx({}, {}))], {"adr", "waivers"})
ok("ADR-011 honours audit_waive", not [f for f in kept if f[1] == "ADR-011-oldpath"], kept)

# ADR-007 registry path comes from the schema and points at a real folder
reg = audit.trap_registry()
ok("trap registry read from schema", reg.endswith("/") and (VAULT / reg).is_dir() and any((VAULT / reg).glob("TR-*.md")), reg)

# Package : deferral rules (warn-only), positive and negative controls
D = ("def",)
SPEC = "---\ntags:\n  - task-spec\n---\n"
zombie = note("- [ ] old task \U0001F4C5 2026-01-01\n")
ok("DEF-archived fires in 04-Archive/", "DEF-archived" in rules("04-Archive/Z.md", zombie, D), rules("04-Archive/Z.md", zombie, D))
ok("DEF-archived silent outside archive", "DEF-archived" not in rules("01-Projects/Z.md", zombie, D))
loose = SPEC + note(_U(r"\u0646\u0628\u0646\u064a\u0647 \u0644\u0627\u062d\u0642\u0627\u064b \u0644\u0645\u0627 \u064a\u062c\u0647\u0632 \u0627\u0644\u0628\u0646\u0643\n"))
aok("DEF-untracked fires in a task-spec", "DEF-untracked" in rules("U.md", loose, D), rules("U.md", loose, D))
tracked = SPEC + note(_U(r"- [ ] \u0646\u0628\u0646\u064a\u0647 \u0644\u0627\u062d\u0642\u0627\u064b [id:: D-01] [state:: \"a\"] [kill:: \"b\"]\n"))
ok("DEF-untracked silent with an id in the paragraph", "DEF-untracked" not in rules("V.md", tracked, D), rules("V.md", tracked, D))
noun = SPEC + note(_U(r"## \u0627\u0644\u0645\u0624\u062c\u064e\u0651\u0644\u0627\u062a\n\n\u0642\u0633\u0645 \u0627\u0644\u0645\u0624\u062c\u064e\u0651\u0644\u0627\u062a \u0628\u0627\u0644\u0645\u0646\u0637\u0642\u0629\n"))
ok(_U(r"DEF-untracked ignores the noun \u00ab\u0627\u0644\u0645\u0624\u062c\u0644\u0627\u062a\u00bb"), "DEF-untracked" not in rules("N.md", noun, D), rules("N.md", noun, D))
ok("DEF-untracked skips archived specs", "DEF-untracked" not in rules("04-Archive/U.md", loose, D))
ok("DEF-untracked silent in untagged notes", "DEF-untracked" not in rules("W.md", note(_U(r"\u0646\u0628\u0646\u064a\u0647 \u0644\u0627\u062d\u0642\u0627\u064b\n")), D))
ok("DEF-untracked silent inside fenced code", "DEF-untracked" not in rules("X.md", SPEC + note("```\nlater\n```\n"), D))
half = note("- [ ] x [id:: D-02] [state:: \"a\"] \U0001F4C5 2026-12-01\n")
ok("DEF-incomplete fires without kill", "DEF-incomplete" in rules("H.md", half, D), rules("H.md", half, D))
ok("DEF-incomplete silent on a full item", "DEF-incomplete" not in rules("V.md", tracked, D))
ok("DEF early exit: a plain note with a deferral word and no id yields nothing", audit.deferral_findings("P.md", "do it later\n", {}) == [])
ok("DEF early exit never hides an archived dated task", [f[1] for f in audit.deferral_findings("04-Archive/A.md", "- [ ] x \U0001F4C5 2026-01-01\n", {})] == ["DEF-archived"])
ok("DEF early exit never hides an untracked deferral in a spec file", [f[1] for f in audit.deferral_findings("S.md", "we will do it later\n", {"tags": ["task-spec"]})] == ["DEF-untracked"])
ok("DEF-snooze fires at 2", "DEF-snooze" in rules("S.md", note("- [ ] x [id:: D-03] [state:: \"a\"] [kill:: \"b\"] [snoozed:: 2]\n"), D))
ok("DEF-snooze silent at 1", "DEF-snooze" not in rules("S.md", note("- [ ] x [id:: D-03] [state:: \"a\"] [kill:: \"b\"] [snoozed:: 1]\n"), D))


# The club rules live in the mother vault only; a release ships neither the rules nor their tests.
if club_rules is None:
    print("SKIP CLUB-*: the club rules are not part of this tree")
else:
    # ExampleClub club rules (club_rules.py, warn-only), positive and negative controls
    def club(path, text, extra=None):
        texts = {path: text, **(extra or {})}
        ctx = audit.Ctx(texts, {k: parse(v) for k, v in texts.items()})
        return sorted({f[1] for f in audit.findings_for(path, text, {"club"}, 4000, ctx)})


    def fm(*lines):
        return "---\n" + "\n".join(lines) + "\n---\n"


    EV = ("tags:", "  - exampleclub-event", "contexts:", "  - exampleclub-tech")
    done = fm(*EV, "status: done")
    ok("CLUB-no-aar fires on a done event without the fixed heading", "CLUB-no-aar" in club("01-Projects/E.md", done + note(_U(r"## \u0628\u0639\u062f \u0627\u0644\u0633\u064a\u0634\u0646\n"))), club("01-Projects/E.md", done + note(_U(r"## \u0628\u0639\u062f \u0627\u0644\u0633\u064a\u0634\u0646\n"))))
    ok(_U(r"CLUB-no-aar silent with \u00ab\u0628\u0639\u062f \u0627\u0644\u0641\u0639\u0627\u0644\u064a\u0629 (AAR)\u00bb"), "CLUB-no-aar" not in club("01-Projects/E.md", done + note(_U(r"## \u0628\u0639\u062f \u0627\u0644\u0641\u0639\u0627\u0644\u064a\u0629 (AAR)\n"))))
    ok("CLUB-no-aar silent while active", "CLUB-no-aar" not in club("01-Projects/E.md", fm(*EV, "status: active") + note("")))
    PROJ = {_U(r"01-Projects/\u062d\u062f\u062b.md"): _U(r"# \u062d\u062f\u062b\n")}
    sched = fm("idea_stage: scheduled")
    ok("CLUB-idea-unlinked fires without a project link", "CLUB-idea-unlinked" in club("B/I.md", sched + note(_U(r"\u0641\u0643\u0631\u0629\n")), PROJ), club("B/I.md", sched + note(_U(r"\u0641\u0643\u0631\u0629\n")), PROJ))
    ok("CLUB-idea-unlinked silent with a project link", "CLUB-idea-unlinked" not in club("B/I.md", sched + note(_U(r"\u0645\u0634\u0631\u0648\u0639\u0647\u0627 [[\u062d\u062f\u062b]]\n")), PROJ))
    ok("CLUB-idea-unlinked silent on a seed", "CLUB-idea-unlinked" not in club("B/I.md", fm("idea_stage: seed") + note(_U(r"\u0641\u0643\u0631\u0629\n")), PROJ))
    person = fm("contexts:", "  - exampleclub-tech/pr")
    ok(
        "CLUB-no-consent fires on a club person",
        "CLUB-no-consent" in club(club_rules.PEOPLE + "P.md", person + note("")),
        club(club_rules.PEOPLE + "P.md", person + note("")),
    )
    ok(
        "CLUB-no-consent silent with consent_on",
        "CLUB-no-consent" not in club(
            club_rules.PEOPLE + "P.md",
            fm("contexts:", "  - ai-community", "consent_on: 2026-10-01") + note(""),
        ),
    )
    ok(
        "CLUB-no-consent silent on a non-club person",
        "CLUB-no-consent" not in club(club_rules.PEOPLE + "P.md", fm("contexts:", "  - contest/x-1") + note("")),
    )
    ok("CLUB-context reads the guide dictionary", club_rules_dict := club_rules.dictionary(), "guide table missing")
    good = fm("contexts:", "  - exampleschool-cohort-7", "  - contest/x-1", "  - exampleclub-tech/activities")
    ok("CLUB-context silent on dictionary values", "CLUB-context" not in club("N.md", good + note("")), club("N.md", good + note("")))
    ok("CLUB-context fires on an unknown value", "CLUB-context" in club("N.md", fm("contexts:", "  - exampleclub") + note("")))
    ok("CLUB-context fires on a reserved value", "CLUB-context" in club("N.md", fm("contexts:", "  - ai-community/ai") + note("")))
    ok("CLUB-context fires on an event with empty contexts", "CLUB-context" in club("01-Projects/E.md", fm("tags:", "  - exampleclub-event", "contexts: []") + note("")))
    ok("CLUB rules skip Templates/", not club("Templates/Club-Event.md", fm("tags:", "  - exampleclub-event", "contexts: []", "attendance: 0") + note("")))
    for bad in ("attendance: 0", "attendance: \"20\"", "attendance: true", "attendance: 12.5"):
        ok(f"CLUB-attendance fires on {bad}", "CLUB-attendance" in club("N.md", fm(bad) + note("")), club("N.md", fm(bad) + note("")))
    ok("CLUB-attendance silent on 20", "CLUB-attendance" not in club("N.md", fm("attendance: 20") + note("")))
    ok("CLUB-attendance fires on an inline estimate", "CLUB-attendance" in club("N.md", note(_U(r"- 2026-10-06 \u2014 \u062c\u0644\u0633\u0629 [attendance:: ~15]\n"))))
    ok("CLUB-attendance silent on an inline count", "CLUB-attendance" not in club("N.md", note(_U(r"- 2026-10-06 \u2014 \u062c\u0644\u0633\u0629 [attendance:: 12]\n"))))
    ok("CLUB-role reads the guide role card", club_rules.role_values(), "role card missing")
    P = club_rules.PEOPLE + "P.md"
    CP = ("contexts:", "  - exampleclub-tech/pr", "consent_on: 2026-10-01")
    ok("CLUB-role fires on a value outside the card", "CLUB-role" in club(P, fm(*CP, "role:", _U(r"  - \u0631\u0626\u064a\u0633 \u0642\u0633\u0645 Sales")) + note("")), club(P, fm(*CP, "role:", _U(r"  - \u0631\u0626\u064a\u0633 \u0642\u0633\u0645 Sales")) + note("")))
    ok("CLUB-role fires on the old co-president title", "CLUB-role" in club(P, fm(*CP, "role:", _U(r"  - \u0631\u0626\u064a\u0633 \u0645\u0634\u0627\u0631\u0643")) + note("")))
    ok("CLUB-role silent on card values", "CLUB-role" not in club(P, fm(*CP, "role:", _U(r"  - \u0639\u0636\u0648 \u0642\u0633\u0645 Public Relations"), _U(r"  - \u0645\u0633\u062a\u0634\u0627\u0631\u0629 Marketing"), _U(r"  - \u0627\u0644\u0645\u0646\u062a\u0648\u0631\u0629 (Mentor \u00b7 Senior Lead)")) + note("")))
    ok("CLUB-role silent on a listed role outside the structure", "CLUB-role" not in club(P, fm(*CP, "role:", _U(r"  - \u0645\u0635\u0645\u0645\u0629")) + note("")))
    ok("CLUB-role silent on a non-club person", "CLUB-role" not in club(P, fm("contexts:", "  - contest/x-1", "role:", _U(r"  - \u0631\u0626\u064a\u0633 \u0642\u0633\u0645 Sales")) + note("")))
    ok("CLUB-role silent outside the people folder", "CLUB-role" not in club("N.md", fm(*CP, "role:", _U(r"  - \u0631\u0626\u064a\u0633 \u0642\u0633\u0645 Sales")) + note("")))

    # AD03 X05: stage-2 club rules, all warn; the day and the pause are pinned so the results do not drift
    from datetime import date as _day
    from _vaultlib import Pause as _Pause
    cr = club_rules
    cr.TODAY, cr._PAUSE = _day(2026, 10, 14), None
    E = "01-Projects/E.md"


    def ev(*extra, body=""):
        return fm(*EV, "status: active", *extra) + note(body)


    def logi(asked=None, ann=None, risk=True):
        rows = ([_U(r"- \u0627\u0644\u0625\u0630\u0646:: ") + f"{asked}"] if asked is not None else []) + ([_U(r"- \u0627\u0644\u0625\u0639\u0644\u0627\u0646:: ") + f"{ann}"] if ann is not None else [])
        return _U(r"## \u0627\u0644\u0644\u0648\u062c\u0633\u062a\u064a\u0627\u062a\n\n") + "\n".join(rows) + "\n" + (_U(r"\n## \u0627\u0644\u062e\u0637\u0631\n\n- **\u0627\u0644\u0645\u064a\u0632\u0627\u0646\u064a\u0629:** \u0635\u0641\u0631\n") if risk else "")


    ok("CLUB-announce-early fires: announced before the request", "CLUB-announce-early" in club(E, ev(body=logi("2026-10-05", "2026-10-01"))), club(E, ev(body=logi("2026-10-05", "2026-10-01"))))
    ok("CLUB-announce-early fires: announced with no request sent", "CLUB-announce-early" in club(E, ev(body=logi("", "2026-10-01"))))
    ok("CLUB-announce-early silent: announced after the request", "CLUB-announce-early" not in club(E, ev(body=logi("2026-09-01", "2026-09-05"))))
    ok("CLUB-announce-early silent: no guest line", "CLUB-announce-early" not in club(E, ev(body=logi(None, "2026-10-01"))))
    ok("CLUB-guest-lead fires: request 10 days before the date", "CLUB-guest-lead" in club(E, ev("date: 2026-11-10", body=logi("2026-10-31"))), club(E, ev("date: 2026-11-10", body=logi("2026-10-31"))))
    ok("CLUB-guest-lead silent: request 21 days before", "CLUB-guest-lead" not in club(E, ev("date: 2026-11-21", body=logi("2026-10-31"))))
    ok("CLUB-guest-lead fires: no request and the date is 10 days away", "CLUB-guest-lead" in club(E, ev("date: 2026-10-24", body=logi(""))))
    ok("CLUB-guest-lead silent: no request but the date is 30 days away", "CLUB-guest-lead" not in club(E, ev("date: 2026-11-13", body=logi(""))))
    ok("CLUB-guest-lead silent: no guest line", "CLUB-guest-lead" not in club(E, ev("date: 2026-10-24", body=logi(None, ""))))
    ok(_U(r"CLUB-no-risk fires: guest event without \u00ab\u0627\u0644\u062e\u0637\u0631\u00bb"), "CLUB-no-risk" in club(E, ev(body=logi("", None, risk=False))), club(E, ev(body=logi("", None, risk=False))))
    ok(_U(r"CLUB-no-risk fires: announced event without \u00ab\u0627\u0644\u062e\u0637\u0631\u00bb"), "CLUB-no-risk" in club(E, ev(body=logi(None, "2026-10-01", risk=False))))
    ok(_U(r"CLUB-no-risk silent: guest event with \u00ab\u0627\u0644\u062e\u0637\u0631\u00bb"), "CLUB-no-risk" not in club(E, ev(body=logi("", None))))
    ok("CLUB-no-risk silent: small session, no guest, not announced", "CLUB-no-risk" not in club(E, ev(body=logi(None, "", risk=False))))
    ok("CLUB-no-risk silent on the template", "CLUB-no-risk" not in club("Templates/Club-Event.md", ev(body=logi("", "", risk=False))))
    ok("CLUB-no-aar (widened) fires: date 8 days ago, not done", "CLUB-no-aar" in club(E, ev("date: 2026-10-06")), club(E, ev("date: 2026-10-06")))
    ok("CLUB-no-aar (widened) silent: date 7 days ago", "CLUB-no-aar" not in club(E, ev("date: 2026-10-07")))
    ok(_U(r"CLUB-no-aar (widened) silent on a series with \u00ab\u0633\u062c\u0644 \u0627\u0644\u062c\u0644\u0633\u0627\u062a\u00bb"), "CLUB-no-aar" not in club(E, ev("date: 2026-09-01", body=_U(r"## \u0633\u062c\u0644 \u0627\u0644\u062c\u0644\u0633\u0627\u062a\n"))))
    ok("stage-2 rules skip 04-Archive/", not {"CLUB-no-aar", "CLUB-no-risk", "CLUB-guest-lead"} & set(club("04-Archive/E.md", ev("date: 2026-09-01", body=logi("", "2026-09-01", risk=False)))))
    ok("CLUB-date-line fires on a non-date value", "CLUB-date-line" in club(E, ev(body=logi(_U(r"\u0642\u0631\u064a\u0628")))), club(E, ev(body=logi(_U(r"\u0642\u0631\u064a\u0628")))))
    ok("CLUB-date-line silent on an empty value", "CLUB-date-line" not in club(E, ev(body=logi("", ""))))
    ok("date lines inside code are not read", not {"CLUB-announce-early", "CLUB-no-risk"} & set(club(E, ev(body=_U(r"```\n- \u0627\u0644\u0625\u0630\u0646:: \n- \u0627\u0644\u0625\u0639\u0644\u0627\u0646:: 2026-10-01\n```\n")))))
    cr._PAUSE = _Pause(_day(2026, 10, 1), _day(2026, 10, 31))
    ok("pause: CLUB-no-aar window frozen (paused days do not count)", "CLUB-no-aar" not in club(E, ev("date: 2026-09-28")), club(E, ev("date: 2026-09-28")))
    ok("pause: CLUB-no-aar still fires on days before the pause", "CLUB-no-aar" in club(E, ev("date: 2026-09-20")))
    ok("pause: CLUB-guest-lead countdown frozen", "CLUB-guest-lead" not in club(E, ev("date: 2026-10-24", body=logi(""))))
    ok("pause: fixed request-to-date gap still checked", "CLUB-guest-lead" in club(E, ev("date: 2026-11-10", body=logi("2026-10-31"))))
    ok("active_days subtracts the paused days", cr.active_days(_day(2026, 9, 28), _day(2026, 11, 2), cr._PAUSE) == 4, cr.active_days(_day(2026, 9, 28), _day(2026, 11, 2), cr._PAUSE))
    cr._PAUSE = None
    IDEA = ("tags:", "  - exampleclub-idea", "idea_stage: ready", "contexts:", "  - exampleclub-tech")
    FULL = _U(r"## \u0645\u062a\u0637\u0644\u0628\u0627\u062a \u0627\u0644\u062a\u0646\u0641\u064a\u0630\n\n- **\u0635\u0627\u062d\u0628:** \u0633\u0639\u0648\u062f\n- **\u0625\u0630\u0646:** \u0645\u0627 \u064a\u062d\u062a\u0627\u062c\n- **\u062a\u0643\u0644\u0641\u0629:** \u0635\u0641\u0631\n- **\u0645\u0648\u0639\u062f:** \u0627\u0644\u0623\u0633\u0628\u0648\u0639 \u0627\u0644\u062c\u0627\u064a\n- **\u0641\u0631\u0636\u064a\u0629:** \u0646\u062a\u0648\u0642\u0639 \u0625\u0646 \u0662\u0660 \u064a\u062d\u0636\u0631\u0648\u0646\n")
    ok("CLUB-ready-unmet silent with all five lines", "CLUB-ready-unmet" not in club("B/I.md", fm(*IDEA) + note(FULL)), club("B/I.md", fm(*IDEA) + note(FULL)))
    ok("CLUB-ready-unmet fires when a line is missing", "CLUB-ready-unmet" in club("B/I.md", fm(*IDEA) + note(FULL.replace(_U(r"- **\u0645\u0648\u0639\u062f:** \u0627\u0644\u0623\u0633\u0628\u0648\u0639 \u0627\u0644\u062c\u0627\u064a\n"), ""))))
    ok("CLUB-ready-unmet fires when a line is empty", "CLUB-ready-unmet" in club("B/I.md", fm(*IDEA) + note(FULL.replace(_U(r"\u0627\u0644\u0623\u0633\u0628\u0648\u0639 \u0627\u0644\u062c\u0627\u064a"), ""))))
    ok("CLUB-ready-unmet silent on a seed", "CLUB-ready-unmet" not in club("B/I.md", fm(*IDEA[:2], "idea_stage: seed") + note("")))
    cr.TODAY, cr._PAUSE = None, cr._UNSET


# AD02 D10 (K16): a key written twice in one mapping
dup = audit.yaml_dup_keys("keys:\n  scope: {type: string}\n  other: 1\n  scope: {type: list}\nlist: [a, a]\n")
ok("FM-schema-dupkey finds the repeated key with both lines", dup == [(4, "scope", 2)], dup)
ok("FM-schema-dupkey: repeated list items are not keys", audit.yaml_dup_keys("a: [x, x]\nb:\n  - y\n  - y\n") == [])
ok("FM-schema-dupkey: the real schema has none", audit.yaml_dup_keys((VAULT / audit.SCHEMA_FILE).read_text(encoding="utf-8")) == [],
   audit.yaml_dup_keys((VAULT / audit.SCHEMA_FILE).read_text(encoding="utf-8")))

# T-20b, W13: the error registry kinds (tool, design, process, build); only tool needs `tools`
TRAP = "AI-Agent/traps/TR-9001.md"


def trap_rules(kind=None, tools=True):
    k = f"kind: {kind}\n" if kind else ""
    t = "" if not tools else "tools:\n  - exec_python\n"
    text = f"---\nid: TR-9001\n{k}{t}rule: x\nstatus: active\nsuperseded_by: \"\"\n---\n- body\n"
    caps = "`exec_python`"
    texts, docs = {TRAP: text, audit.CAPS: caps}, {TRAP: parse(text), audit.CAPS: parse(caps)}
    return sorted({f[1] for f in audit.registry_findings(texts, docs, {TRAP}, "AI-Agent/traps/")})


ok("RG-kind: build is a known trap kind", "RG-kind" not in trap_rules("build", tools=False), trap_rules("build", tools=False))
ok("RG-kind: design and process stay known", all("RG-kind" not in trap_rules(k, tools=False) for k in ("design", "process")))
ok("RG-kind: an unknown kind warns", "RG-kind" in trap_rules("habit", tools=False), trap_rules("habit", tools=False))
ok("RG-kind: no kind means tool", "RG-kind" not in trap_rules(None))
ok("RG-tools: a build error needs no tools", "RG-tools" not in trap_rules("build", tools=False))
ok("RG-tools: a tool error without tools is refused", "RG-tools" in trap_rules("tool", tools=False), trap_rules("tool", tools=False))

failed = [x for x in R if not x[1]]


# --- katex check (TR-0022, AD08-C2-02) ---
import audit as _A
_orig_read = _A.read
_texts = []
_A.read = lambda p: _texts[0]

def katex_of(text):
    _texts.clear(); _texts.append(text)
    return _A.katex_findings(["x.md"], {"x.md": None}, None)

ok("katex: bare dollar caught", katex_of("this costs $5 today") != [])
ok("katex: math span passes", katex_of("Euler said $x = 1$ nicely") == [])
ok("katex: block math passes", katex_of("$$\ne = mc^2\n$$") == [])
ok("katex: escaped dollar passes", katex_of("price is \\$5 only") == [])
ok("katex: dollar in inline code passes", katex_of("run `grep $HOME` now") == [])
ok("katex: dollar in fence passes", katex_of("```bash\necho $HOME\n```") == [])
# SHW-T84: a finding names the real line and column, and the properties at the top hold none
for _kname, _ktext, _kwant in (
        ("after a code block of five lines", "a\n```\n1\n2\n3\n```\nit cost $5\n", [(7, 9)]),
        ("after a formula block of several lines", "$$\nx\ny\n$$\nit cost $5\n", [(5, 9)]),
        ("after inline code", "run `ls -la` for $5\n", [(1, 18)]),
        ("after an escaped sign", "\\$4 or $5\n", [(1, 8)]),
        ("on two lines", "one $5\ntwo $6\n", [(1, 5), (2, 5)]),
        ("twice on one line", "from $5 to $10\n", []),
        ("around a code block, on its fence lines", "a $5 ```\nx\n``` b $6\n", []),
        ("in the properties", '---\nprice: "$5"\n---\nText.\n', []),
        ("in the text under the properties", '---\nprice: "$5"\n---\nIt cost $6.\n', [(4, 9)]),
        ("under two lines that hold no properties", "---\n---\nIt cost $6.\n", [(3, 9)]),
        ("between two rules in the text", "Text.\n\n---\nIt cost $6.\n---\n", [(4, 9)]),
        ("under a header that is never closed", "---\nprice: $5\n", [(2, 8)])):
    _kgot = [(f[3], int(f[5].split("(column ")[1].split(")")[0])) for f in katex_of(_ktext)]
    ok(f"katex: a dollar sign {_kname}", _kgot == _kwant, _kgot)
_A.read = _orig_read

# --- T-02b: profile gating, lazy rule imports, genesis HEAD, overlay skip ---
import os as _os
import shutil as _shutil
import sqlite3 as _sq
import subprocess as _sp
import sys as _sys
import tempfile as _tf
from pathlib import Path as _P

_REAL = _A.VAULT


def _tmp_vault(profile_text, notes):
    root = _P(_tf.mkdtemp(prefix="audit-profile-"))
    (root / "AI-Agent" / "schema").mkdir(parents=True)
    (root / "AI-Agent" / "config").mkdir()
    _shutil.copy(_REAL / "AI-Agent" / "gate_baseline.json", root / "AI-Agent" / "gate_baseline.json")
    _shutil.copy(_REAL / "AI-Agent" / "schema" / "frontmatter.yaml", root / "AI-Agent" / "schema" / "frontmatter.yaml")
    if profile_text is not None:
        (root / "AI-Agent" / "config" / "release_profile.yaml").write_text(profile_text, encoding="utf-8")
    for name, body in notes.items():
        f = root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body, encoding="utf-8")
    return root


def _run_audit(root, *args):
    env = dict(_os.environ, VAULT=str(root))
    r = _sp.run([_sys.executable, str(_P(_A.__file__)), "--no-cache", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120)
    return r.stdout + r.stderr


_PROF = "mode: vault\nlanguage: ar\nowner:\n  name: X\n  aliases: []\nheadings:\n  next_steps: []\n  progress_log: []\n"
_PROF += "checks:\n  disabled: %s\npaths:\n  live_doc: ''\n  system_homes: []\n  collector_exclude_prefixes: []\nmarkdown:\n  md024_siblings_only_files: []\n"
_DUP = "# T\n\n## same\n\nx\n\n## same\n\ny\n"
_roots = []
try:
    r0 = _tmp_vault(_PROF % "[]", {"n.md": _DUP}); _roots.append(r0)
    out0 = _run_audit(r0, "--check", "headings", "--min", "info")
    ok("T-02b: dup heading fires with no disabled checks", "R1-dup" in out0, out0[-300:])
    r1 = _tmp_vault(_PROF % "[headings]", {"n.md": _DUP}); _roots.append(r1)
    out1 = _run_audit(r1, "--check", "headings,schema", "--min", "info")
    ok("T-02b: profile disables headings", "R1-dup" not in out1 and "AUDIT" in out1, out1[-300:])
    r2 = _tmp_vault(_PROF % "[secrets]", {"n.md": _DUP}); _roots.append(r2)
    out2 = _run_audit(r2, "--check", "headings,schema,secrets", "--min", "info")
    ok("T-02b: untouchable check stays active and profile is reported invalid",
       "PROFILE-invalid" in out2 and "secrets" in next((l for l in out2.splitlines() if l.startswith("AUDIT")), ""), out2[-400:])
    r3 = _tmp_vault(_PROF % "[]", {"AI-Agent/release-overlay/o.md": _DUP, "n.md": "# T\n\n## a\n"}); _roots.append(r3)
    out3 = _run_audit(r3, "--check", "headings", "--min", "info")
    ok("T-02b: release-overlay notes are skipped", "release-overlay" not in out3 and "R1-dup" not in out3, out3[-300:])
    _probe = _sp.run([_sys.executable, "-c",
                      "import sys; sys.path.insert(0, %r); import audit; print(sorted(m for m in ('arch_rules', 'club_rules') if m in sys.modules))" % str(_P(_A.__file__).parent)],
                     capture_output=True, text=True, encoding="utf-8", errors="replace", env=dict(_os.environ, VAULT=str(_REAL)))
    ok("T-02b: arch_rules/club_rules not imported at module load", _probe.stdout.strip() == "[]", _probe.stdout + _probe.stderr)
finally:
    for _r in _roots:
        _shutil.rmtree(_r, ignore_errors=True)

# T-02d: operations.md ceiling replaces the drift rule when limits.operations_md_max_tokens is set
_roots2 = []
try:
    _big = "word " * 3000
    def _ops_vault(ceiling):
        v = _tmp_vault(_PROF % "[]" + f"limits:\n  read_cap_bytes: 0\n  operations_md_max_tokens: {ceiling}\n",
                       {"AI-Agent/operations.md": _big, "AI-Agent/rules.md": "r\n", "AI-Agent/handoff.md": "h\n"})
        _shutil.copy(_REAL / "AI-Agent" / "g06_baseline.json", v / "AI-Agent" / "g06_baseline.json")
        _roots2.append(v)
        return _run_audit(v, "--check", "g06", "--min", "info")
    o_off = _ops_vault(0)
    vok("T-02d: ceiling off keeps the drift rule on operations.md",
        "G06-tokens-loaded" in o_off and "G06-ops-ceiling" not in o_off, o_off[-300:])
    o_low = _ops_vault(100)

    def _drift(out: str) -> list[str]:
        return [row for row in out.splitlines() if "G06-tokens-loaded" in row and "operations_md_tokens" in row]
    vok("T-02d: over the ceiling warns G06-ops-ceiling and skips the drift rule",
        "G06-ops-ceiling" in o_low and not _drift(o_low), o_low[-300:])
    o_hi = _ops_vault(25000)
    vok("T-02d: under the ceiling is silent", "G06-ops-ceiling" not in o_hi and not _drift(o_hi), o_hi[-300:])
finally:
    for _r in _roots2:
        _shutil.rmtree(_r, ignore_errors=True)

# T-02d: owner and people folder come from the profile
aok("T-02d: owner recognised by Arabic name", _A.is_vault_owner(_U(r"\u0633\u0639\u0648\u062f \u0627\u0644\u062d\u0645\u0627\u062f\u064a")))
_latin = [x for x in _A.load_profile(_A.VAULT)["owner"]["aliases"] if x.isascii()]
aok("T-02d: owner recognised by Latin alias, any case", bool(_latin) and all(_A.is_vault_owner(x.lower()) and _A.is_vault_owner(x.upper() + " (lead)") for x in _latin))
ok("T-02d: a stranger is not the owner", not _A.is_vault_owner(_U(r"[[\u0644\u064a\u0644\u0649-\u0627\u0644\u063a\u0627\u0645\u062f\u064a]]")) and not _A.is_vault_owner("Layla"))
ok("T-02d: people_dir default", _A.people_dir() == _A.locale_value("PEOPLE_DIR", "02-Areas/People"), _A.people_dir())
_rv = _tmp_vault(_PROF.replace("name: X\n  aliases: []", "name: Rhea Stone\n  aliases: [R. Stone]") % "[]"
                 + "limits:\n  read_cap_bytes: 0\n  operations_md_max_tokens: 0\n", {})
_old_v = _A.VAULT
try:
    _A.VAULT = _rv
    ok("T-02d: profile owner replaces the built-in names",
       _A.is_vault_owner("rhea stone") and _A.is_vault_owner("R. Stone") and not _A.is_vault_owner(_U(r"\u0633\u0639\u0648\u062f \u0627\u0644\u062d\u0645\u0627\u062f\u064a")))
    ok("T-02d: people_dir falls back when the profile leaves it empty", _A.people_dir() == _A.locale_value("PEOPLE_DIR", "02-Areas/People"))
    (_rv / "AI-Agent" / "config" / "release_profile.yaml").write_text(
        (_rv / "AI-Agent" / "config" / "release_profile.yaml").read_text(encoding="utf-8").replace("paths:\n", "paths:\n  people_dir: 02-Areas/People/\n"), encoding="utf-8")
    _A._PROFILE_CACHE.clear()
    ok("T-02d: people_dir from the profile, trailing slash trimmed", _A.people_dir() == "02-Areas/People", _A.people_dir())
finally:
    _A.VAULT = _old_v
    _A._PROFILE_CACHE.clear()
    _shutil.rmtree(_rv, ignore_errors=True)

# gatehash on the JSONL ledger (S19a, T-1): side 1 reads row bodies from the files, side 2 compares each working file
# with the same file at HEAD, legacy.jsonl is history, and no SQLite file is ever needed.
# A git hook runs with GIT_DIR / GIT_INDEX_FILE (and friends) set; a child git in a temp repo must not inherit them
# (it failed under the pre-commit hook of a linked worktree). Scrub them for the rest of this run.
import json as _json

from _vaultlib import scrub_git_env as _scrub_git_env

_scrub_git_env()
_GIT = ["-c", "user.name=t", "-c", "user.email=t@t"]
_HX = "ab12" * 4
_LREL = "AI-Agent/state/ledger"


def _gate_line(title: str, with_hash: bool) -> str:
    body = {"gate": "g", "cycle": 1}
    if with_hash:
        body["state_hash"] = _HX
    return _json.dumps({"v": 1, "ts": "2026-12-19T10:00:00+00:00", "title": title, "kind": "jev_gate",
                        "body": _json.dumps(body), "content_hash": title * 8}) + "\n"


def _gatehash(root: _P) -> list:
    return _A.gatehash_findings({}, root / _LREL, _LREL, _A.git_bytes)


def _rules_of(found: list, rule: str) -> list:
    return [f for f in found if f[1] == rule]


_g = _P(_tf.mkdtemp(prefix="audit-gatehash-"))
try:
    _sp.run(["git", "-C", str(_g), "init", "-q"], check=True)
    _led = _g / "AI-Agent" / "state" / "ledger"
    _led.mkdir(parents=True)
    (_led / "a-host.jsonl").write_text(_gate_line("old", False), encoding="utf-8")
    _A.VAULT = _g
    gen = _gatehash(_g)
    ok("T-02b: genesis HEAD gives no gatehash-no-ledger", not _rules_of(gen, "gatehash-no-ledger"), gen)
    _sp.run(["git", "-C", str(_g), *_GIT, "add", "-A"], check=True)
    _sp.run(["git", "-C", str(_g), *_GIT, "commit", "-q", "-m", "x"], check=True)
    with (_led / "a-host.jsonl").open("a", encoding="utf-8") as _fh:
        _fh.write(_gate_line("new", False) + _gate_line("fine", True))
    (_led / "b-host.jsonl").write_text(_gate_line("bnew", False), encoding="utf-8")
    (_led / "legacy.jsonl").write_text(_gate_line("history", False), encoding="utf-8")
    gh = _gatehash(_g)
    warned = sorted((f[2], f[3], f[4]) for f in _rules_of(gh, "gatehash-ledger-gate"))
    ok("S19a-GH1: a new gate row without state_hash warns, an old one does not, legacy.jsonl is history",
       warned == [(_LREL + "/a-host.jsonl", 2, "entry newnewnewnew"),
                  (_LREL + "/b-host.jsonl", 1, "entry bnewbnewbnew")], gh)
    ok("S19a-GH2: a file missing from HEAD has all its lines new, and no SQLite anywhere is no error",
       not _rules_of(gh, "gatehash-no-ledger") and not list(_g.rglob("*.sqlite3")), gh)
    _cite = "state_" + "hash=" + _HX
    _note = "a " + _cite + "\nb state_" + "hash=" + "cd34" * 4 + "\n"
    gh = _A.gatehash_findings({"n.md": _note}, _led, _LREL, _A.git_bytes)
    _unreg = [f[3] for f in _rules_of(gh, "gatehash-unregistered")]
    ok("S19a-GH3: a hash cited in a note is found in a JSONL body", _unreg == [2], gh)
    with (_led / "b-host.jsonl").open("a", encoding="utf-8") as _fh:
        _fh.write("{broken\n")
    ok("S19a-GH4: a broken JSONL line gives gatehash-no-ledger", _rules_of(_gatehash(_g), "gatehash-no-ledger"))
    _shutil.rmtree(_led)
    ok("S19a-GH5: a missing ledger folder gives gatehash-no-ledger", _rules_of(_gatehash(_g), "gatehash-no-ledger"))
finally:
    _A.VAULT = _REAL
    _shutil.rmtree(_g, ignore_errors=True)

# S13 on a fresh clone (S19a, T-1): decision-ledger.sqlite3 is a local cache, so a clone has no file or no send_log
_rs = _tmp_vault(_PROF % "[]", {"n.md": "# T\n\n## a\n"})
try:
    _out = _run_audit(_rs, "--check", "s13", "--min", "info")
    ok("S19a-S13a: no ledger file on a fresh clone is info, with the same message",
       "S13-ledger-missing" in _out
       and not [ln for ln in _out.splitlines() if "S13-ledger-missing" in ln and ln.startswith("error")],
       _out[-400:])
    _sdb = _rs / "AI-Agent" / "state" / "decision-ledger.sqlite3"
    _sdb.parent.mkdir(parents=True, exist_ok=True)
    _sq.connect(str(_sdb)).close()
    _out = _run_audit(_rs, "--check", "s13", "--min", "info")
    ok("S19a-S13b: a ledger file with no send_log table is info, not S13-broken",
       "S13-broken" not in _out and "S13-no-evidence" in _out
       and not [ln for ln in _out.splitlines() if "S13-no-evidence" in ln and ln.startswith("error")], _out[-400:])
finally:
    _shutil.rmtree(_rs, ignore_errors=True)

# T-02 gate: a vault without AI-Agent/operations.md must not crash the full audit (release ships no ops log)
_rn = _tmp_vault(_PROF % "[]", {"n.md": "# T\n\n## a\n"})
try:
    _on = _run_audit(_rn, "--ratchet")
    ok("T-02gate: no operations.md -> no traceback, gate verdict printed", "Traceback" not in _on and "GATE " in _on, _on[-400:])
finally:
    _shutil.rmtree(_rn, ignore_errors=True)

# T-04b: consumer_drift in a release has no progress note; the profile decides which counters are required
_MAP = "---\nstatus: active\ntags: [x]\ncreated: 2026-11-12\n---\ncounters:\n  skills: 1\n  tools: 1\n"
_rv = _tmp_vault(_PROF.replace("mode: vault", "mode: release") % "[]", {"AI-Agent/schema/consumer-map.yaml": _MAP, "AI-Agent/skills/s/SKILL.md": "---\nname: s\ndescription: d\n---\n# S\n", "AI-Agent/scripts/t.py": "x = 1\n"})
_vv = _tmp_vault(_PROF % "[]", {"AI-Agent/schema/consumer-map.yaml": _MAP, "AI-Agent/skills/s/SKILL.md": "---\nname: s\ndescription: d\n---\n# S\n", "AI-Agent/scripts/t.py": "x = 1\n"})
try:
    _o = _run_audit(_rv, "--check", "consumer_drift", "--min", "info")
    ok("T-04b: release mode needs no progress note for consumer_drift", "CDRIFT" not in _o and "Traceback" not in _o, _o[-300:])
    _o = _run_audit(_vv, "--check", "consumer_drift", "--min", "info")
    ok("T-04b: vault mode still requires the progress counter (map or note missing is reported)", "CDRIFT" in _o, _o[-300:])
    (_rv / "AI-Agent" / "scripts" / "u.py").write_text("x = 2\n", encoding="utf-8")
    _o = _run_audit(_rv, "--check", "consumer_drift", "--min", "info")
    ok("T-04b: release mode still catches a tool-count drift", "CDRIFT-drift" in _o and "tools" in _o, _o[-300:])
finally:
    _shutil.rmtree(_rv, ignore_errors=True)
    _shutil.rmtree(_vv, ignore_errors=True)

# T-05a: markdown.md024_siblings_only_files is read (it was defined in the profile but never applied)
_CHG = "# Changelog\n\n## [1.1.0]\n\n### Added\n- a\n\n## [1.0.0]\n\n### Added\n- b\n"
_SIB = _PROF.replace("markdown:\n  md024_siblings_only_files: []\n", "markdown:\n  md024_siblings_only_files: ['CHANGELOG.md']\n")
_rs1, _rs2 = _tmp_vault(_SIB % "[]", {"CHANGELOG.md": _CHG, "other.md": _CHG}), _tmp_vault(_PROF % "[]", {"CHANGELOG.md": _CHG})
_rs3 = _tmp_vault(_SIB % "[]", {"CHANGELOG.md": "# Changelog\n\n## [1.0.0]\n\n### Added\n- a\n\n### Added\n- b\n"})
try:
    _o1 = _run_audit(_rs1, "--check", "headings", "--min", "info")
    ok("T-05a: a listed file may repeat a heading under different parents", "R1-dup\tCHANGELOG.md" not in _o1, _o1[-300:])
    ok("T-05a: an unlisted file with the same repeats is still R1-dup", "R1-dup" in _o1 and "other.md" in _o1, _o1[-300:])
    ok("T-05a: without the profile key the changelog repeats are R1-dup", "R1-dup" in _run_audit(_rs2, "--check", "headings", "--min", "info"))
    ok("T-05a: true siblings with the same title are still R1-dup in a listed file", "R1-dup" in _run_audit(_rs3, "--check", "headings", "--min", "info"))
finally:
    for _r in (_rs1, _rs2, _rs3):
        _shutil.rmtree(_r, ignore_errors=True)

# T-05: the secrets check scans hidden text everywhere and, in a release, every note; the mother vault keeps the narrow scope
_ghp = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
_hi = "Zx9Qp" + "L2mVb" + "7TnR4" + "sKc8W" + "dE1yU" + "h5Jg3Aa"
_NOTE = "---\ntags: [x]\ncreated: 2026-11-01\narea: '[[n]]'\n---\n# T\n\nleak " + _ghp + "\n\nAPI_KEY = " + _hi + "\n"
_BIDI = "---\ntags: [x]\ncreated: 2026-11-01\narea: '[[n]]'\n---\n# T\n\nhidden \u202e text\n"
_sv = _tmp_vault(_PROF % "[]", {"03-Resources/r.md": _NOTE, "03-Resources/b.md": _BIDI, "AI-Agent/handoff.md": "---\ntags: [x]\ncreated: 2026-11-01\n---\n# H\n\n" + _ghp + "\n"})
_sr = _tmp_vault(_PROF.replace("mode: vault", "mode: release") % "[]", {"03-Resources/r.md": _NOTE, "03-Resources/b.md": _BIDI})
try:
    _ov = _run_audit(_sv, "--check", "secrets", "--min", "info")
    # AD13 D7 changed this policy (decided at Gate 2): a credential shape is an error in every note, entropy stays narrow
    ok("T-05: vault mode flags a credential shape in a research note (AD13 D7) but not entropy",
       "SECRET-leak-2\t03-Resources/r.md" in _ov.replace(" ", "\t") or ("SECRET-leak-2" in _ov and "03-Resources/r.md" in _ov), _ov[-400:])
    ok("T-05: vault mode does not report entropy for a research note", "SECRET-entropy" not in _ov, _ov[-400:])
    ok("T-05: vault mode still scans an instruction-path file", "SECRET-leak-2" in _ov and "handoff.md" in _ov, _ov[-400:])
    ok("T-05: hidden bidirectional text is an error in any mode", "BIDI-control" in _ov and "03-Resources/b.md" in _ov, _ov[-400:])
    _orr = _run_audit(_sr, "--check", "secrets", "--min", "info")
    ok("T-05: release mode scans every note: credential shape and entropy are errors", "SECRET-leak-2" in _orr and "SECRET-entropy" in _orr and "03-Resources/r.md" in _orr, _orr[-400:])
    ok("T-05: release mode also reports the bidi note", "BIDI-control" in _orr, _orr[-300:])
    ok("T-05: a leak blocks the gate (exit 1 under --ratchet)", _sp.run([_sys.executable, str(_P(_A.__file__)), "--no-cache", "--ratchet", "--check", "secrets"], capture_output=True, text=True, encoding="utf-8", errors="replace", env=dict(_os.environ, VAULT=str(_sr)), timeout=120).returncode == 1)
    # AD13 D7: placeholder-aware wide scope, non-note files, people-folder warnings
    _fk = "sk" + "_live" + "_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
    _ph = "sk" + "_live" + "_" + "x" * 24
    _hdr = "---\ntags: [x]\ncreated: 2026-11-01\narea: '[[n]]'\n---\n# T\n\n"
    _PEOPLE = _A.locale_value("PEOPLE_DIR", "02-Areas/People") + "/p.md"   # the folder of this tree: Arabic in the mother, English in a release
    _iban = "SA" + "03" + "8000" + "0000" + "6080" + "1016" + "7519"
    _d7 = _tmp_vault(_PROF % "[]", {"03-Resources/live.md": _hdr + "key " + _fk + "\n", "03-Resources/doc.md": _hdr + "key " + _ph + "\n",
                                    "AI-Agent/cfg.json": '{"k": "' + _fk + '"}\n', "AI-Agent/state/run.json": '{"k": "' + _fk + '"}\n',
                                    "AI-Agent/scripts/ok.py": 'KEY = "' + _ph + '"\n', "AI-Agent/big.json": '{"k": "' + _fk + '"}' + " " * 1_100_000,
                                    _PEOPLE: _hdr + "iban " + _iban + "\nmobile 0512345678\nid number 1234567890\n",
                                    "03-Resources/notpeople.md": _hdr + "iban " + _iban + "\n"})
    try:
        _o7 = _run_audit(_d7, "--check", "secrets", "--min", "info")
        _leaks = [l for l in _o7.splitlines() if "SECRET-leak" in l]
        ok("T-d7a: a credential shape in a note is an error, a placeholder in a note is not",
           any("03-Resources/live.md" in l for l in _leaks) and not any("doc.md" in l for l in _leaks), _o7[-500:])
        ok("T-d7b: a credential shape in a config file is an error; run data, a placeholder in a script and a file over 1 MB are not",
           any("AI-Agent/cfg.json" in l for l in _leaks) and not any(x in l for l in _leaks for x in ("state/run.json", "scripts/ok.py", "big.json")), _o7[-500:])
        ok("T-d7c: the finding never prints the value", _fk[:20] not in _o7, _o7[-300:])
        ok("T-d7d: the people folder warns about IBAN, mobile and a named identity number",
           all(any(k in l and "\twarn\t" in l.replace(" ", "\t") or (k in l and "warn" in l) for l in _o7.splitlines()) for k in ("PII-iban", "PII-mobile", "PII-national-id")), _o7[-600:])
        ok("T-d7e: personal-data shapes outside the people folder are not reported", "notpeople.md" not in "\n".join(l for l in _o7.splitlines() if "PII" in l), _o7[-400:])
        # a git repository: an ignored local file is never scanned, a tracked one is
        import subprocess as _sp2
        _g = _tmp_vault(_PROF % "[]", {"cfg.json": '{"k": "' + _fk + '"}\n', "local.json": '{"k": "' + _fk + '"}\n', ".gitignore": "local.json\n"})
        try:
            _sp2.run(["git", "init", "-q"], cwd=_g, check=True)
            _og = _run_audit(_g, "--check", "secrets", "--min", "info")
            ok("T-d7f: with a repository, an ignored file is skipped and an unignored one is scanned", "cfg.json" in _og and "local.json" not in _og, _og[-400:])
        finally:
            _shutil.rmtree(_g, ignore_errors=True)
        _only_pii = _tmp_vault(_PROF % "[]", {_PEOPLE: _hdr + "iban " + _iban + "\n"})
        try:
            ok("T-d7g: a personal-data warning does not block the gate", _sp.run([_sys.executable, str(_P(_A.__file__)), "--no-cache", "--ratchet", "--check", "secrets"], capture_output=True, text=True, encoding="utf-8", errors="replace", env=dict(_os.environ, VAULT=str(_only_pii)), timeout=120).returncode == 0)
        finally:
            _shutil.rmtree(_only_pii, ignore_errors=True)
        # D7 retrofit: shapes adapted from gitleaks reach notes and non-note files, with exclusions
        _npm = "npm" + "_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
        _ghp2 = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
        _fill = "filler " * 30000
        _d7b = _tmp_vault(_PROF % "[]", {"03-Resources/npm.md": _hdr + "token " + _npm + "\n", "AI-Agent/schema/secret-shapes.json": '{"x": "' + _npm + '"}\n',
                                         ".obsidian/plugins/x/main.js": 'var t = "' + _npm + '";\n', "AI-Agent/cfg.js": 'var t = "' + _npm + '";\n',
                                         "AI-Agent/bignpm.js": 'var t = "' + _npm + '";\n' + _fill, "AI-Agent/bigghp.js": 'var t = "' + _ghp2 + '";\n' + _fill})
        try:
            _ob = [l for l in _run_audit(_d7b, "--check", "secrets", "--min", "info").splitlines() if "SECRET-leak" in l]
            ok("T-d7h: an adapted shape in a note is an error named by its gitleaks rule", any("SECRET-leak-gl-npm-access-token" in l and "npm.md" in l for l in _ob), _ob)
            ok("T-d7i: an adapted shape in a script is an error", any("AI-Agent/cfg.js" in l for l in _ob), _ob)
            ok("T-d7j: the shapes file and third-party plugin code are not scanned", not any(x in l for l in _ob for x in ("secret-shapes.json", ".obsidian")), _ob)
            ok("T-d7k: over the size cap only the built-in shapes run", any("bigghp.js" in l and "SECRET-leak-2" in l for l in _ob) and not any("bignpm.js" in l for l in _ob), _ob)
        finally:
            _shutil.rmtree(_d7b, ignore_errors=True)
        # E7 prior-art retrofit: string-literal dynamic imports are judged by the ADR-006 policy too
        _dv = _tmp_vault(_PROF % "[]", {"AI-Agent/scripts/dyn_bad.py": "import importlib\nm = importlib.import_module('requests')\n",
                                        "AI-Agent/scripts/dyn_ok.py": "import importlib\nm = importlib.import_module('json')\nn = __import__('os')\n",
                                        "AI-Agent/scripts/dyn_computed.py": "import importlib\nname = 'req' + 'uests'\nm = importlib.import_module(name)\n",
                                        "AI-Agent/scripts/dyn_static.py": "import requests\n"})
        try:
            _ov2 = [l for l in _run_audit(_dv, "--check", "adr", "--min", "info").splitlines() if "ADR-006-imports" in l]
            ok("T-e7a: a string-literal dynamic import of an unapproved module is an ADR-006 error", any("dyn_bad.py" in l and "requests" in l for l in _ov2), _ov2)
            ok("T-e7b: allowed or computed dynamic imports are not findings", not any(x in l for l in _ov2 for x in ("dyn_ok.py", "dyn_computed.py")), _ov2)
            ok("T-e7c: the static import is still found", any("dyn_static.py" in l for l in _ov2), _ov2)
            # a cache row written before the dynamic-import rule (a plain sha1, module set without `requests`) must not hide the finding
            import sqlite3 as _sq
            def _cached(*a):
                r = _sp.run([_sys.executable, str(_P(_A.__file__)), *a], capture_output=True, text=True, encoding="utf-8", errors="replace", env=dict(_os.environ, VAULT=str(_dv)), timeout=120)
                return r.stdout + r.stderr
            _cached("--check", "adr", "--min", "info")
            _dbp = _dv / "AI-Agent" / "state" / "vault-index.sqlite3"
            _stale_done = False
            if _dbp.exists():
                _c = _sq.connect(str(_dbp))
                try:
                    rows = _c.execute("SELECT path, sha1 FROM adr_py_cache").fetchall()
                    for p_, s_ in rows:
                        _c.execute("UPDATE adr_py_cache SET sha1 = ?, mods_json = ? WHERE path = ?", (s_.replace("+dyn", ""), '["importlib"]', p_))
                    _c.commit()
                    _stale_done = bool(rows)
                finally:
                    _c.close()
            _again = [l for l in _cached("--check", "adr", "--min", "info").splitlines() if "ADR-006-imports" in l]
            ok("T-e7d: a cache row from before the rule does not hide a dynamic import", _stale_done and any("dyn_bad.py" in l and "requests" in l for l in _again), (_stale_done, _again))
        finally:
            _shutil.rmtree(_dv, ignore_errors=True)
    finally:
        _shutil.rmtree(_d7, ignore_errors=True)
finally:
    _shutil.rmtree(_sv, ignore_errors=True)
    _shutil.rmtree(_sr, ignore_errors=True)

# --- AD13 E1: R19 (wikilink to a missing file) and R20 (backtick path that does not exist) ---
def finds(path, text, rule):
    ctx = audit.Ctx({"T.md": TARGET, path: text}, {"T.md": parse(TARGET), path: parse(text)})
    return [f for f in audit.findings_for(path, text, {"links"}, 4000, ctx) if f[1] == rule]


NOPE = "zzNoSuchNoteQ9"
ok("R19: a link to a missing note is flagged (warn)", [f[0] for f in finds("A.md", f"x [[{NOPE}]]\n", "R19-missing-note")] == ["warn"])
ok("R19: an existing note is not flagged", finds("A.md", "x [[T]]\n", "R19-missing-note") == [])
ok("R19: alias text does not matter, the target does", finds("A.md", "x [[T|label]]\n", "R19-missing-note") == []
   and len(finds("A.md", f"x [[{NOPE}|label]]\n", "R19-missing-note")) == 1)
ok("R19: fragment and block links check the note", finds("A.md", "x [[T#real]] [[T#^b1]]\n", "R19-missing-note") == []
   and len(finds("A.md", f"x [[{NOPE}#h]]\n", "R19-missing-note")) == 1)
ok("R19: a path form resolves by its file name, case-insensitively", finds("A.md", "x [[some/dir/t]] [[T.md]]\n", "R19-missing-note") == [])
ok("R19: an escaped pipe inside a table cell still names the note", len(finds("A.md", f"| a |\n|---|\n| [[{NOPE}\\|x]] |\n", "R19-missing-note")) == 1)
ok("R19: placeholders and empty targets are not flagged", finds("A.md", "x [[<% tp.file.title %>]] [[...]] [[{{name}}]]\n", "R19-missing-note") == [])
ok("R19: code spans and fenced code are not flagged", finds("A.md", f"`[[{NOPE}]]`\n\n```\n[[{NOPE}]]\n```\n", "R19-missing-note") == [])
ok("R19: templates, fixtures and raw research are skipped", all(finds(pth, f"x [[{NOPE}]]\n", "R19-missing-note") == []
   for pth in ("Templates/x.md", "AI-Agent/fixtures/x.md", "04-Archive/agent-research-2026-10/research/x.md", "card-template/x.md")))
ok("R19: the archive is info, not warn", [f[0] for f in finds("04-Archive/x.md", f"x [[{NOPE}]]\n", "R19-missing-note")] == ["info"])
ok("R19: a missing image embed is flagged, the line number is right", [f[3] for f in finds("A.md", f"a\n\n![[{NOPE}.png]]\n", "R19-missing-note")] == [3])
aok("R19: the vault owner is never a missing note", finds("A.md", "x [[" + audit._profile_cached()["owner"]["name"] + "]]\n", "R19-missing-note") == [])
GONE = "01-Projects/zzNoSuchFolderQ9/gone.md"
ok("R20: a missing backtick path is flagged (info)", [f[0] for f in finds("A.md", f"see `{GONE}`\n", "R20-missing-path")] == ["info"])
ok("R20: an existing path, with a line suffix or a closing period, is not flagged",
   finds("A.md", "see `AI-Agent/handoff.md:16` and `AI-Agent/handoff.md`.\n", "R20-missing-path") == [])
ok("R20: a marker word on the line exempts it", finds("A.md", f"planned: `{GONE}`\n", "R20-missing-path") == []
   and finds("A.md", f"`{GONE}` (renamed)\n", "R20-missing-path") == [])
ok("R20: fenced code, placeholders, ellipsis and generated folders are not flagged",
   finds("A.md", f"```\n`{GONE}`\n```\n`01-Projects/<name>/x.md` `01-Projects/a/*.md` `01-Projects/long\u2026` `AI-Agent/state/zz.json`\n", "R20-missing-path") == [])
ok("R20: archive and skill files are skipped", all(finds(pth, f"see `{GONE}`\n", "R20-missing-path") == [] for pth in ("04-Archive/x.md", "AI-Agent/skills/x/SKILL.md")))
ok("R20: only vault-folder paths count (a URL or a bare file name does not)", finds("A.md", "`https://x.org/a/b.md` `notes.md` `zzother/app.py`\n", "R20-missing-path") == [])
ok("R20: negative control, the same line without a marker fires", len(finds("A.md", f"see `{GONE}`\n", "R20-missing-path")) == 1)

# --- Fable review: a task line with an impossible due date must not crash the gate ---
_rd = _tmp_vault(_PROF % "[]", {"n.md": "# T\n\n- [ ] typo \U0001F4C5 2026-02-30\n- [ ] real \U0001F4C5 2020-01-01\n"})
try:
    _od = _run_audit(_rd, "--check", "due", "--min", "info")
    ok("due: an impossible date on a task line does not crash the audit", "Traceback" not in _od and "AUDIT " in _od, _od[-400:])
    ok("due: the impossible date is reported on its line (warn, never blocks)", "warn\tDUE-invalid\tn.md:3" in _od, _od[-400:])
    ok("due: control, the valid overdue line next to it is still reported", "DUE-now\tn.md:4" in _od, _od[-400:])
finally:
    _shutil.rmtree(_rd, ignore_errors=True)

# --- Fable review: --new-since must see changed notes whose names are not ASCII (git quotes such paths by default) ---
_AR1, _AR2 = _U(r"\u0645\u0644\u0627\u062d\u0638\u0629.md"), _U(r"\u062c\u062f\u064a\u062f\u0629.md")
_rg = _tmp_vault(_PROF % "[]", {_AR1: "# T\n\n## a\n", "ascii.md": "# T\n\n## a\n"})
try:
    _gitc = ["git", "-C", str(_rg), "-c", "user.name=t", "-c", "user.email=t@t"]
    _sp.run(_gitc + ["init", "-q"], check=True)
    _sp.run(_gitc + ["add", "-A"], check=True)
    _sp.run(_gitc + ["commit", "-q", "-m", "base"], check=True)
    (_rg / _AR1).write_text(_DUP, encoding="utf-8")        # tracked, modified
    (_rg / "ascii.md").write_text(_DUP, encoding="utf-8")  # control: an ASCII name was always seen
    (_rg / _AR2).write_text(_DUP, encoding="utf-8")        # untracked
    _og = _run_audit(_rg, "--new-since", "HEAD", "--check", "headings", "--min", "info")
    ok("new-since: control, a changed ASCII-named note is audited", "R1-dup\tascii.md" in _og, _og[-500:])
    ok("new-since: a changed non-ASCII-named note is audited", "R1-dup\t" + _AR1 in _og, _og[-500:])
    ok("new-since: an untracked non-ASCII-named note is audited", "R1-dup\t" + _AR2 in _og, _og[-500:])
finally:
    _shutil.rmtree(_rg, ignore_errors=True)

# --- Fable review: `created` must be a date; only a str was refused, so an empty value or a number passed the gate ---
_fmn = lambda v: "---\ntags:\n  - x\ncreated: %s\n---\n# T\n" % v
_rc = _tmp_vault(_PROF % "[]", {"01-Projects/empty.md": _fmn(""), "01-Projects/num.md": _fmn("20261116"), "01-Projects/stamp.md": _fmn("2026-11-16 10:30:00"),
                               "01-Projects/quoted.md": _fmn('"2026-11-16"'), "01-Projects/good.md": _fmn("2026-11-16"), "Templates/t.md": _fmn('"<% tp.date.now() %>"')})
try:
    _oc = _run_audit(_rc, "--check", "schema", "--min", "info", "--limit", "200")
    _hit = lambda n: ("FM-created-type\t" + n + ":") in _oc
    ok("created: control, a quoted date (str) is refused as before", _hit("01-Projects/quoted.md"), _oc[-500:])
    ok("created: an empty value is refused", _hit("01-Projects/empty.md"), _oc[-500:])
    ok("created: a number is refused", _hit("01-Projects/num.md"), _oc[-500:])
    ok("created: a timestamp is refused (ADR-010: a raw date, never a timestamp)", _hit("01-Projects/stamp.md"), _oc[-500:])
    ok("created: a raw ISO date passes and a template placeholder stays exempt", not _hit("01-Projects/good.md") and not _hit("Templates/t.md") and "Traceback" not in _oc, _oc[-500:])
finally:
    _shutil.rmtree(_rc, ignore_errors=True)

# --- Step 5: FM-nonlatin-digit covers the date keys FM-created-type does not ---
_fmd = lambda k, v: "---\ntags:\n  - x\ncreated: 2026-11-16\n%s: %s\n---\n# T\n" % (k, v)
_rd = _tmp_vault(_PROF % "[]", {"01-Projects/ar-due.md": _fmd("due", _U(r"\u0662\u0660\u0662\u0666-\u0661\u0661-\u0662\u0660")), "01-Projects/fa-reviewed.md": _fmd("last_reviewed", _U(r"\u06f2\u06f0\u06f2\u06f6-\u06f1\u06f1-\u06f2\u06f0")),
                               "01-Projects/ok-due.md": _fmd("due", "2026-11-20"), "01-Projects/title-digits.md": _U(r"---\ntags:\n  - x\ncreated: 2026-11-16\ntitle: \u0662\u0660\u0662\u0666\n---\n# T\n")})
try:
    _od = _run_audit(_rd, "--check", "schema", "--min", "info", "--limit", "200")
    _hd = lambda n: ("FM-nonlatin-digit\t" + n + ":") in _od
    ok("nonlatin-digit: an Arabic-Indic due date is flagged", _hd("01-Projects/ar-due.md"), _od[-500:])
    ok("nonlatin-digit: an Extended Arabic-Indic last_reviewed is flagged", _hd("01-Projects/fa-reviewed.md"), _od[-500:])
    ok("nonlatin-digit: an ASCII date and a non-date key with digits are not", not _hd("01-Projects/ok-due.md") and not _hd("01-Projects/title-digits.md") and "Traceback" not in _od, _od[-500:])
finally:
    _shutil.rmtree(_rd, ignore_errors=True)

# --- AD13 E1 prior-art retrofit: R21 inline Markdown links (MkDocs validation classes not_found, absolute_links, unrecognized_links) ---
NOF = "zzNoSuchFileQ9.md"
ok("R21: a relative link to a missing file is flagged (warn)", [f[0] for f in finds("A.md", f"x [t]({NOF}) y\n", "R21-missing-link")] == ["warn"])
ok("R21: an existing target passes with a fragment, a query and percent escapes",
   finds("A.md", "[t](AI-Agent/handoff.md#x) [u](AI-Agent/handoff.md?a=1) [v](AI-Agent/schema/consumer%2Dmap.yaml)\n", "R21-missing-link") == [])
ok("R21: a missing image is flagged", len(finds("A.md", "![i](zzNoPicQ9.png)\n", "R21-missing-link")) == 1)
ok("R21: external links, mail links and anchors are not checked",
   finds("A.md", "[a](https://example.com/zz) [b](mailto:x@y.z) [c](#section) [d](tel:123)\n", "R21-missing-link") == [])
ok("R21: fenced code and inline code are ignored", finds("A.md", f"```\n[t]({NOF})\n```\n\nand `[t]({NOF})` here\n", "R21-missing-link") == [])
ok("R21: the angle-bracket destination form is read and checked", len(finds("A.md", "[t](<zz No Such Q9.md>)\n", "R21-missing-link")) == 1)
ok("R21: a target without an extension resolves as a note name", finds("A.md", "[t](T)\n", "R21-missing-link") == [] and len(finds("A.md", "[t](zzNoStemQ9)\n", "R21-missing-link")) == 1)
ok("R21: a wikilink is not an inline link", finds("A.md", "[[T]] [[zzNoSuchNoteQ9]]\n", "R21-missing-link") == [])
ok("R21: the archive reports at info, a skipped folder reports nothing",
   [f[0] for f in finds("04-Archive/A.md", f"[t]({NOF})\n", "R21-missing-link")] == ["info"] and finds("Templates/A.md", f"[t]({NOF})\n", "R21-missing-link") == [])
ok("R21: a file URL and an absolute path are absolute links (warn)",
   [f[0] for f in finds("A.md", "[a](file:///home/alice/x/y.md)\n", "R21-absolute-link")] == ["warn"] and len(finds("A.md", "[b](/home/alice/x/y.md)\n", "R21-absolute-link")) == 1
   and len(finds("A.md", "[c](C:/Users/x/y.md)\n", "R21-absolute-link")) == 1)
ok("R21: a destination with an unencoded space or parenthesis is a malformed link",
   len(finds("A.md", "[a](file:///home/alice/My Vault (Work) (Copy)/x.md)\n", "R21-malformed-link")) == 1 and finds("A.md", "[a](file:///home/alice/My Vault (Work) (Copy)/x.md)\n", "R21-absolute-link") == [])
many = "\n\n".join(f"[l{i}](file:///home/alice/My Vault (Work) (Copy)/n{i}.md)" for i in range(5)) + "\n"
got21 = finds("A.md", many, "R21-malformed-link")
ok("R21: repeated bad links in one note give one finding with their count", len(got21) == 1 and "5 such links" in got21[0][-1], got21)
ok("R21: an encoded file URL is absolute, not malformed", len(finds("A.md", "[a](file:///home/alice/My%20Vault%20%28Work%29/x.md)\n", "R21-absolute-link")) == 1
   and finds("A.md", "[a](file:///home/alice/My%20Vault%20%28Work%29/x.md)\n", "R21-malformed-link") == [])
ok("R21: a path written with ./ resolves like any relative path", finds("A.md", "[a](./AI-Agent/handoff.md) [b](./AI-Agent/schema/consumer%2Dmap.yaml#L3)\n", "R21-missing-link") == []
   and len(finds("A.md", "[a](./zzNoSuchFileQ9.md)\n", "R21-missing-link")) == 1)
ok("R21: a relative link written with an ordinary slash path is never absolute", finds("A.md", "[a](AI-Agent/handoff.md) [b](../AI-Agent/handoff.md)\n", "R21-absolute-link") == [])

# --- secrets scan cache (AD13 perf, 2026-11-19): findings cached by the text's sha1; a cached run equals a no-cache run ---
import re as _re_c
import sqlite3 as _sq3
_fk2 = "sk" + "_live" + "_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
_hd = "---\ntags: [x]\ncreated: 2026-11-01\narea: '[[n]]'\n---\n# T\n\n"
_cv = _tmp_vault(_PROF % "[]", {"03-Resources/leak.md": _hd + "key " + _fk2 + "\n", "03-Resources/clean.md": _hd + "nothing here\n"})


def _run_cached(root, *args):
    env = dict(_os.environ, VAULT=str(root))
    r = _sp.run([_sys.executable, str(_P(_A.__file__)), "--ratchet", "--check", "secrets", "--min", "info", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=180)
    return r.stdout + r.stderr


def _cs(o):
    m = _re_c.search(r"CACHE-SECRETS hits=(\d+) misses=(\d+)", o)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _fl(o):
    return sorted(l for l in o.splitlines() if "SECRET-" in l)


try:
    _c1 = _run_cached(_cv)
    _c2 = _run_cached(_cv)
    _nc = _run_cached(_cv, "--no-cache")
    ok("secrets cache: the first run scans every text, the second reads them all from the cache", _cs(_c1) and _cs(_c1)[0] == 0 and _cs(_c1)[1] >= 2 and _cs(_c2) == (_cs(_c1)[1], 0), (_cs(_c1), _cs(_c2)))
    ok("secrets cache: the findings of a cached run equal those of a no-cache run", _fl(_c1) == _fl(_c2) == _fl(_nc) and len(_fl(_c1)) >= 1, (_fl(_c1), _fl(_c2), _fl(_nc)))
    ok("secrets cache: --no-cache never touches the cache", _cs(_nc) is None, _cs(_nc))
    (_cv / "03-Resources" / "clean.md").write_text(_hd + "now key " + _fk2 + "\n", encoding="utf-8")
    _c3 = _run_cached(_cv)
    ok("secrets cache: an edited text is rescanned and its new finding appears", _cs(_c3) and _cs(_c3)[1] == 1 and "clean.md" in "\n".join(_fl(_c3))
       and "clean.md" not in "\n".join(_fl(_c1)), (_cs(_c3), _fl(_c3)))
    _db = _cv / "AI-Agent" / "state" / "vault-index.sqlite3"
    _cn = _sq3.connect(str(_db))
    _cn.execute("UPDATE secrets_scan_cache SET code_sha1 = 'other-code'")
    _cn.commit(); _cn.close()
    _c4 = _run_cached(_cv)
    ok("secrets cache: rows made by other code or another shapes file are dropped and rescanned", _cs(_c4) and _cs(_c4)[0] == 0 and _fl(_c4) == _fl(_c3), (_cs(_c4), _fl(_c4)))
finally:
    _shutil.rmtree(_cv, ignore_errors=True)

# --- sigkey reads key_file and fingerprint from release_profile.yaml ---
_skv = _tmp_vault(_PROF % "[]" + "sigkey:\n  key_file: ''\n  fingerprint: ''\n", {})
try:
    _skr = _run_audit(_skv, "--check", "sigkey", "--min", "info")
    ok("sigkey: reads configuration from release_profile.yaml and flags missing config loudly",
       "SIGKEY-missing" in _skr and "release_profile.yaml" in _skr and "Traceback" not in _skr, _skr[-300:])
finally:
    _shutil.rmtree(_skv, ignore_errors=True)

# --- SHW-T51: the audit is the guard behind a pre-commit that a member edited ---
import privacy_local as _PL

_LN = "---\ntype: note\nprivacy: %s\n---\n# N\nmy own text\n"
_SURE = '#!/bin/sh\n"$PY" AI-Agent/scripts/privacy_local.py %s || exit 1\n'
_lgenv = {k: v for k, v in _os.environ.items() if not k.startswith("GIT_")}
_LQ = _LN % "private" + "\nprivacy: local\n"
_lv = _tmp_vault(_PROF % "[]", {"00-Inbox/my health.md": _LN % "local", "00-Inbox/how.md": _LQ})


def _lgit(*a: str) -> str:
    _who = ("-c", "user.name=t", "-c", "user.email=t@t.invalid", "-c", "core.hooksPath=/dev/null")
    return _sp.run(["git", "-C", str(_lv), *_who, *a], capture_output=True, text=True, encoding="utf-8",
                   errors="replace", env=_lgenv, check=True).stdout


def _laudit() -> tuple:
    env = dict(_lgenv, VAULT=str(_lv))
    r = _sp.run([_sys.executable, str(_P(_A.__file__)), "--no-cache", "--check", "secrets", "--ratchet"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120, check=False)
    return r.returncode, r.stdout


def _lhook(name: str, text: str) -> None:
    (_lv / ".githooks").mkdir(exist_ok=True)
    (_lv / ".githooks" / name).write_text(text, encoding="utf-8")
    (_lv / ".githooks" / name).chmod(0o755)


try:
    _l0 = _laudit()
    ok("local notes: silent where there is no git repository", _l0[0] == 0 and "LOCAL-" not in _l0[1], _l0)
    _lgit("init", "-q", "-b", "main")
    _lhook("pre-commit", "#!/bin/sh\nAI-Agent/vault-python AI-Agent/scripts/audit.py --ratchet || exit 1\n")
    _lgit("add", "00-Inbox")
    _l1 = _laudit()
    _lcmd = _PL.COMMAND + " set '00-Inbox/my health.md'"
    ok("local notes: an error with an old pre-commit, for the note that says so in its header alone",
       _l1[0] == 1 and "error\tLOCAL-in-git\t00-Inbox/my health.md" in _l1[1] and "how.md" not in _l1[1]
       and _lcmd in _l1[1], _l1)
    _lt = _l1[1].rstrip("\n").split("\n")
    _lfirst = "Nothing was saved to GitHub: this backup was stopped."
    _lat = max(i for i, x in enumerate(_lt) if x.startswith(_lfirst) or i == 0)
    _lb = "\n".join(_lt[_lat:-1])
    _lparts = ("Nothing was saved to GitHub", "00-Inbox/my health.md is marked to stay", "Nothing is lost")
    _lp = [_lb.find(w) for w in (*_lparts, "tell your agent", _lcmd, "still on GitHub")]
    ok("local notes: the plain words are in their order, with no word of git", -1 not in _lp and _lp == sorted(_lp)
       and not [w for w in ("index", "hook", "ratchet", "staged") if w in _lb.lower()], (_lp, _lb))
    ok("local notes: the plain words are the last lines", _lt[_lat - 1] == "" and len(_lt) - _lat == 7
       and _lt[-1].startswith("For a technical reader") and "  " + _lcmd in _lt[_lat:], _lt[_lat:])
    _lhook("pre-commit", _SURE % "--staged")
    _l2 = _laudit()
    ok("local notes: a warning and exit 0 with the new pre-commit", _l2[0] == 0 and "warn\tLOCAL-in-git" in _l2[1]
       and "GATE CLEAR" in _l2[1] and "Nothing was saved" not in _l2[1], _l2)
    # the same note in UTF-16, which git grep does not read (SHW-T83)
    (_lv / "00-Inbox/wide.md").write_bytes(b"\xff\xfe" + (_LN % "local").encode("utf-16-le"))
    _lgit("add", "00-Inbox/wide.md")
    _lhook("pre-commit", "#!/bin/sh\nAI-Agent/vault-python AI-Agent/scripts/audit.py --ratchet || exit 1\n")
    _l2 = _laudit()
    ok("local notes: a held note in UTF-16 is an error with an old pre-commit",
       _l2[0] == 1 and "error\tLOCAL-in-git\t00-Inbox/wide.md" in _l2[1], _l2)
    _lgit("rm", "-q", "--cached", "00-Inbox/wide.md")
    (_lv / "00-Inbox/wide.md").unlink()
    _lhook("pre-commit", _SURE % "--staged")
    _lgit("rm", "-q", "--cached", "00-Inbox/my health.md")
    _lgit("commit", "-q", "-m", "no local note")
    ok("local notes: nothing to say when the index holds none", "LOCAL-" not in _laudit()[1])
    _arab = "00-Inbox/" + _U(r"\u0635\u062d\u062a\u064a") + ".md"
    for _rel in ("00-Inbox/my health.md", _arab, "00-Inbox/gone.md"):
        (_lv / _rel).write_text(_LN % "local", encoding="utf-8")
        _lgit("add", "-f", _rel)
    (_lv / "00-Inbox/gone.md").unlink()
    _lhook("pre-commit", "#!/bin/sh\nexit 0\n")
    _l3 = _laudit()
    _lrun = [x[2:] for x in _l3[1][_l3[1].index("Nothing was saved"):].split("\n") if x.startswith("  ")]
    _lpy = f'#!/bin/sh\nexec "{_P(_sys.executable).as_posix()}" "$@"\n'
    (_lv / "AI-Agent/vault-python").write_text(_lpy, encoding="utf-8")
    (_lv / "AI-Agent/vault-python").chmod(0o755)
    (_lv / "AI-Agent/scripts").mkdir()
    for _m in ("privacy_local.py", "_vaultlib.py", "owner_settings.py"):
        _shutil.copy(_P(_A.__file__).parent / _m, _lv / "AI-Agent/scripts" / _m)
    _lenv = _lgenv | {"VAULT": str(_lv)}
    _lrs = [_sp.run(["sh", "-c", x], cwd=_lv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                    env=_lenv, check=False) for x in _lrun]
    _lrc = [(r.returncode, r.stderr) for r in _lrs]
    _lgit("add", "-A", "00-Inbox")
    _l4 = _laudit()
    ok("local notes: the printed lines, run as they are, clear the error, also after git add -A",
       _l3[0] == 1 and len(_lrun) == 3 and [c for c, _e in _lrc] == [0, 0, 0] and _l4[0] == 0
       and "LOCAL-" not in _l4[1] and (_lv / _arab).is_file(), (_lrun, _lrc, _l4))
    (_lv / ".git" / "HEAD").unlink()
    _l5 = _laudit()
    ok("local notes: what cannot be read is an error, not a silence",
       _l5[0] == 1 and "LOCAL-unread" in _l5[1] and "Traceback" not in _l5[1], _l5)
finally:
    _shutil.rmtree(_lv, ignore_errors=True)

# --- SHW-T52: a fault in a member's note stops no save where the profile says `faults_in_notes: warn` ---
_NREL = "mode: release\nlanguage: en\n"   # no line for the setting: the release's own value holds (an edited profile)
_NKEY = "gh" + "p_" + "Zk3vQ9pLw7Rt2Xy8Nb4Mc6Hj1Fd5Gs0AqWe7"
_NFORM = {
    "dup": ("R1-dup", "# T\n\n## same\n\nx\n\n## same\n\ny\n"),
    "glued": ("R13-glued", "I ate two [[dup]]s today.\n"),
    "open": ("R13-unbalanced", "I wanted to write [[ but forgot\n"),
    "gone": ("R12-missing", "# T\n\nSee [[#Old part]].\n"),
    "nested": ("R12-nested", "See [[dup#T#same]].\n"),
    "yaml": ("FM-yaml", "---\ntitle: Meeting: the budget\n---\nText.\n"),
    "team1": ("FM-team-format", "---\nteam: Marketing\n---\nText.\n"),
    "team2": ("FM-team-link", "---\nteam:\n  - Ann\n---\nText.\n"),
    "team3": ("FM-team-missing", "---\nteam:\n  - '[[No One]]'\n---\nText.\n"),
    "team4": ("FM-team-location", "---\nteam:\n  - '[[dup]]'\n---\nText.\n"),
    "curl": ("G13-free-curl", "curl is allowed on the school wifi.\n"),
    "browser": ("G13-unsafe-browser", "browserRunCodeUnsafe is a long word.\n"),
    "channel": ("G13-local-classify", "How to classify a channel on YouTube.\n"),
    "waive": ("D14-waiver-format", "---\naudit_waive: yes\n---\nText.\n"),
}
_NSAFE = {
    "key": ("SECRET-", f"token: {_NKEY}\n"),
    "bidi": ("BIDI-control", "a \u202bpasted\u202c line\n"),
    "bom": ("BOM-midfile", "# A\n\ntext\n\n\ufeff# B\n"),
}
_NAR = _U(r"\u062f\u0641\u062a\u0631")
_NDUP, _NYAML, _NBAD = _NFORM["dup"][1], _NFORM["yaml"][1], _NSAFE["key"][1]
_NGUIDE = "03-Resources/Second-Brain-User-Guide.md"
_nroots: list = []


def _nvault() -> _P:
    root = _tmp_vault(_NREL, {"seed.md": "# Seed\n"})
    _nroots.append(root)
    (root / "release_manifest.json").write_text('{"files": {"%s": "x", "AGENTS.md": "x"}}' % _NGUIDE, encoding="utf-8")
    _ngit(root, "init", "-q", "-b", "main")
    _ngit(root, "add", "-A")
    _ngit(root, "commit", "-q", "-m", "start")
    return root


def _ngit(root: _P, *a: str) -> str:
    who = ("-c", "user.name=t", "-c", "user.email=t@t.invalid", "-c", "core.hooksPath=/dev/null")
    return _sp.run(["git", "-C", str(root), *who, *a], capture_output=True, text=True, encoding="utf-8",
                   errors="replace", env=_lgenv, check=True).stdout


def _nput(root: _P, files: dict, add: bool = False) -> None:
    for name, body in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(body, encoding="utf-8")
    if add:
        _ngit(root, "add", "-f", "--", *files)


def _naudit(root: _P, more: str = "") -> tuple[dict, list, int, str]:
    """({(path, rule): severity} of the errors and warnings, the NOTE lines, exit code, output) of the commit gate."""
    checks = "headings,frontmatter,links,g13,waivers,schema,secrets" + more
    args = ("--no-cache", "--ratchet", "--limit", "9999", "--check", checks)
    r = _sp.run([_sys.executable, str(_P(_A.__file__)), *args],
                capture_output=True, text=True, encoding="utf-8", errors="replace", env=dict(_lgenv, VAULT=str(root)),
                timeout=120, check=False)
    rows = [x.split("\t") for x in r.stdout.splitlines() if x.startswith(("error\t", "warn\t"))]
    found = {(x[2].rsplit(":", 1)[0], x[1]): x[0] for x in rows}
    return found, [x for x in r.stdout.splitlines() if x.startswith("NOTE ")], r.returncode, r.stdout + r.stderr


def _nsoft(root: _P, *faults: tuple[str, str]) -> list[str]:
    """What soften_notes makes of an error (path, rule) in the vault, with its own git. This suite runs at each save of
    a member's note, so only the first three cases below start the whole audit."""
    def git(*a: str) -> str | None:
        r = _sp.run(["git", "-C", str(root), "-c", "core.quotepath=off", *a], capture_output=True, text=True,
                    encoding="utf-8", errors="replace", env=_lgenv, check=False)
        return r.stdout if r.returncode == 0 else None
    return [f[0] for f in _A.soften_notes([("error", r, p, 1, "", "") for p, r in faults], root, git)[0]]


def _nsev(found: dict, path: str, rule: str) -> str:
    return next((s for (p, r), s in found.items() if p == path and r.startswith(rule)), "absent")


try:
    # 1. notes that git does not hold: they stop no save, also with an Arabic name or signs in it that git reads
    _nv = _nvault()
    _nall = {f"my-notes/{k}.md": v for k, v in (_NFORM | _NSAFE).items()}
    _nput(_nv, {k: b for k, (_r, b) in _nall.items()} | {f"my-notes/{_NAR}.md": _NBAD})
    if _os.name != "nt":   # Windows has no such names
        _nput(_nv, {"my-notes/a[b]*c.md": _NBAD, ":a.md": _NBAD})
    _nput(_nv, {"00-Inbox/old.md": _NYAML, "01-Projects/p/notes/old.md": _NBAD})
    _n1, _nl, _nrc, _no = _naudit(_nv)
    _nbad = {k: _nsev(_n1, k, r) for k, (r, _b) in _nall.items() if _nsev(_n1, k, r) != "warn"}
    ok("notes: each fault in a note that git does not hold is a warning", not _nbad and _nrc == 0, (_nbad, _no[-600:]))
    ok("notes: so is one with an Arabic name, and one in a sorted folder",
       [_nsev(_n1, p, "") for p in (f"my-notes/{_NAR}.md", "00-Inbox/old.md", "01-Projects/p/notes/old.md")]
       == ["warn"] * 3 and "error" not in _n1.values(), _n1)
    ok("notes: a note outside the save gets no line of its own", _nl == [], _nl)

    # 2. the same notes in the save: a fault of form is a warning with its line, the three others stop it
    _ngit(_nv, "add", "-A", "my-notes")
    _n2, _nl, _nrc, _no = _naudit(_nv)
    _nbad = {k: _nsev(_n2, f"my-notes/{k}.md", r) for k, (r, _b) in _NFORM.items()}
    ok("notes: a fault of form in a saved note is a warning", set(_nbad.values()) == {"warn"}, _nbad)
    _nmiss = [k for k in _NFORM if sum(x.startswith(f"NOTE my-notes/{k}.md:") for x in _nl) != 1]
    ok("notes: each of them has its line, before the audit's list", not _nmiss and len(_nl) == len(_NFORM)
       and _no.index("NOTE ") < _no.index("\nAUDIT "), (_nmiss, _nl))
    ok("notes: the line says that nothing is stopped, and where a link to a repeated heading leads",
       all("This stops no save; the words stay as they are." in x for x in _nl)
       and [x for x in _nl if "dup.md:7: a heading is there more than once (lines 3,7); a link to it leads to the first"
            in x], _nl[:2])
    _nbad = {k: _nsev(_n2, f"my-notes/{k}.md", r) for k, (r, _b) in _NSAFE.items()}
    ok("notes: a key, hidden direction signs and a byte-order mark in a saved note stop the save",
       _nrc == 1 and set(_nbad.values()) == {"error"}
       and _nsev(_n2, f"my-notes/{_NAR}.md", "SECRET-") == "error", _nbad)
    ok("notes: a file that git does not hold is still loose beside them",
       _nsev(_n2, "01-Projects/p/notes/old.md", "SECRET-") == "warn", _n2)

    # 3. folders where a header is asked for, and the files that instruct an agent
    _nv = _nvault()
    _nput(_nv, {p + "a.md": _NDUP for p in ("my-notes/", "00-Inbox/", "01-Projects/p/notes/")}
          | {"my-notes/y.md": _NYAML, "00-Inbox/y.md": _NYAML, "my-notes/old/AGENTS.md": _NDUP,
             "my-notes/older/AGENTS.md": _NYAML}, add=True)
    _n3, _nl, _nrc, _no = _naudit(_nv)
    ok("notes: a repeated heading is a warning in every folder of notes", all(
        _nsev(_n3, p + "a.md", "R1-dup") == "warn" for p in ("my-notes/", "00-Inbox/", "01-Projects/p/notes/")), _n3)
    ok("notes: a header that does not parse passes only where no header is asked for",
       (_nsev(_n3, "my-notes/y.md", "FM-yaml"), _nsev(_n3, "00-Inbox/y.md", "FM-yaml"), _nrc)
       == ("warn", "error", 1), _n3)
    ok("notes: an AGENTS.md inside a member's old notes is a note", (_nsev(
        _n3, "my-notes/old/AGENTS.md", "R1"), _nsev(_n3, "my-notes/older/AGENTS.md", "FM-yaml"))
        == ("warn", "warn"), _n3)
    # an old AGENTS.md has a class by its name, so a property of its own is an unknown one; its folder asks for none
    _nold = "---\n%s: x\n---\n# A\n"
    _nkeys = {"title": "warn", "audience": "warn", "privacy": None, "Privacy": "error", "privcy": "error",
              "privacy_": "error", "pravicy": "error", "private": "error", "prive": "error"}
    _nv = _nvault()
    _nput(_nv, {f"my-notes/{i}/AGENTS.md": _nold % k for i, k in enumerate(_nkeys)}
          | {p: _nold % "zz" for p in ("01-Projects/p/AGENTS.md", "01-Projects/p/notes/n.md")}, add=True)
    _n3, _nl, _nrc, _no = _naudit(_nv)
    _ngot = {k: _nsev(_n3, f"my-notes/{i}/AGENTS.md", "FM-unknown") for i, k in enumerate(_nkeys)}
    ok("notes: a property of a member's own in an old AGENTS.md is a warning, a misspelt `privacy` is not",
       {k: v for k, v in _ngot.items() if k != "privacy"} == {k: v for k, v in _nkeys.items() if v}, _ngot)
    ok("notes: such a property is said in a line", [x.split(": ")[0] for x in _nl] == [
        "NOTE my-notes/0/AGENTS.md:1", "NOTE my-notes/1/AGENTS.md:1"], _nl)
    ok("notes: an unknown property elsewhere is an error", all(_nsev(_n3, p, "FM-unknown") == "error" for p in (
        "01-Projects/p/AGENTS.md", "01-Projects/p/notes/n.md")), _n3)
    # a slip in `privacy: local`: the privacy step cannot read it, so the note would go up (checker-c, M1)
    _nslips = {"no-colon": ("title: My year\nprivacy local", 3), "indented": ("title: My year\n privacy: local", 3),
               "misspelt": ("title: Me: my year\nprivcy: local", 3), "value": ("privacy: lokal\ntitle: a: b", 2),
               "longer": ("title: a: b\nnote-privacy: local", 3), "private": ("title: a: b\nprivate - local", 3),
               "word": ("title: a: b\nprivacy: here only", 3), "first": ("local: yes\ntitle: a: b", 2),
               "see": ("title: a: b\nvisibility: local", 3), "equals": ("title: a\nnote-privacy = local", 3),
               "arabic": ("title: a: b\n" + _U(r"\u062e\u0635\u0648\u0635\u064a\u0629") + ": local", 3)}
    _nplain = {"budget": "title: Meeting: the budget", "place": "title: a: b\nplace: the shop, local",
               "read": "title: Privacy: what I read", "tags": "title: a: b\ntags: local",
               "own": "title: a: b\nprivacy: private", "personal": "title: a: b\nprivacy: personal",
               "yes": "title: a: b\nprivate: yes", "ends": "title: Food: eat local", "is": "title: a: b\nis_local: 1",
               "topics": "title: a: b\ntopics: [privacy, law]", "lessons": "title: a: b\nprivate lessons: on Monday",
               "notebook": f"title: a: b\n{_NAR}: local"}
    _nv = _nvault()
    _nput(_nv, {f"my-notes/{k}.md": f"---\n{h}\n---\n# A\n" for k, (h, _l) in _nslips.items()}
          | {f"my-notes/{k}.md": f"---\n{h}\n---\n# A\n" for k, h in _nplain.items()}
          | {"my-notes/s/AGENTS.md": "---\nmy_privacy: local\n---\n# A\n"}, add=True)
    _nput(_nv, {"my-notes/loose.md": "---\ntitle: a: b\nprivacy local\n---\n# A\n"})
    _n3, _nl, _nrc, _no = _naudit(_nv)
    _ngot = {k: _nsev(_n3, f"my-notes/{k}.md", "FM-yaml") for k in (*_nslips, *_nplain, "loose")}
    ok("notes: a broken header with a slip in `privacy: local` is an error, a plain one is not", _nrc == 1 and _ngot
       == dict.fromkeys(_nslips, "error") | dict.fromkeys((*_nplain, "loose"), "warn"), _ngot)
    ok("notes: so is `my_privacy: local` in an old AGENTS.md",
       _nsev(_n3, "my-notes/s/AGENTS.md", "FM-unknown") == "error", _n3)
    _nstop = {x.split(": ")[0] for x in _no.splitlines() if x.startswith("STOP ")
              and "keep the note on this machine" in x and "`privacy: local`" in x and "`git add`" in x}
    ok("notes: the save names the note and the line of the slip", _nstop == {"STOP my-notes/s/AGENTS.md:2"} | {
        f"STOP my-notes/{k}.md:{n}" for k, (_h, n) in _nslips.items()}, _nstop)
    _nheld = [(f"my-notes/{k}.md", "FM-yaml") for k in _nslips]
    ok("notes: a slip is an error in a staged note", _nsoft(_nv, *_nheld) == ["error"] * len(_nheld))
    _ngit(_nv, "commit", "-q", "-m", "held")
    ok("notes: a slip in a note that git holds and that is not in this save is a warning",
       _nsoft(_nv, *_nheld) == ["warn"] * len(_nheld), _nsoft(_nv, *_nheld))
    _nmute = _A.soften_notes([("error", r, p, 1, "", "") for p, r in _nheld], _nv, lambda *a: None)[0]
    ok("notes: when git does not say what is in the save, a slip is an error", {f[0] for f in _nmute} == {"error"})
    # the same slip in a header that can be read, where nothing else is wrong (standards-b); beside it what must pass
    _nslips = {"value": "privacy: lokal", "key": "privcy: local", "private": "private: local"}
    _npass = {"public": "privacy: public", "yes": "private: yes", "primary": "primary: local",
              "see": "visibility: local", "right": "privacy: local",
              "comment": "privacy: private  # not local",
              "values": "privacy: private # personal, private, shareable or local",
              "tags": "private_tags: [local, food]", "school": "private school: the local one",
              "vocal": "private lessons: vocal", "car": "private car: loyal customer card",
              "policy": "privacy-policy: https://x.invalid/local"}
    _nin = ("00-Inbox/", "01-Projects/p/notes/")   # folders whose notes have a class
    _nat = {f"my-notes/{k}.md": 3 for k in _nslips} | {p + "slip.md": 2 for p in _nin}
    _nv = _nvault()
    _nput(_nv, {f"my-notes/{k}.md": f"---\ntitle: a\n{h}\n---\n# A\n" for k, h in (_nslips | _npass).items()}
          | {p + "slip.md": "---\nprivacy: lokal\n---\n# A\n" for p in _nin}
          | {p + "right.md": "---\nprivacy: local\n---\n# A\n" for p in _nin}
          | {_NGUIDE: "---\nprivacy: lokal\n---\n# A\n", "AI-Agent/x.md": "---\nprivacy: lokal\n---\n# A\n"}, add=True)
    _nput(_nv, {"my-notes/loose.md": "---\nprivcy: local\n---\n# A\n"})
    _n3, _nl, _nrc, _no = _naudit(_nv)
    ok("notes: a slip in `privacy: local` alone in a saved note is an error, words near it are not", _nrc == 1 and
       {p for p, r in _n3 if r == "LOCAL-slip"} == set(_nat), _n3)
    ok("notes: the save names its line too, once", sorted(x.split(": ")[0] for x in _no.splitlines()
        if x.startswith("STOP ")) == sorted(f"STOP {p}:{n}" for p, n in _nat.items()), _no[:900])
    # what goes up is the text that was added: a note outside the save stops nothing, and a file that was corrected
    # and not added again does (checker-c, M3 and M4)
    _nbad = {"lokal": "privacy: lokal", "broken": "title: My year\nprivacy local",
             "see": "title: a: b\nvisibility: local"}
    _nbad = {f"my-notes/{k}.md": f"---\n{h}\n---\n# A\n" for k, h in _nbad.items()}
    _nv = _nvault()
    _nput(_nv, _nbad | {f"my-notes/edited-{i}.md": "# A\n" for i in range(3)}, add=True)
    _ngit(_nv, "commit", "-q", "-m", "held")
    _nput(_nv, {f"my-notes/edited-{i}.md": b for i, b in enumerate(_nbad.values())})
    _nput(_nv, {"my-notes/next.md": "# N\n"}, add=True)
    _n3, _nl, _nrc, _no = _naudit(_nv)
    ok("notes: a held note with a slip, untouched or edited and not added, stops no save", _nrc == 0
       and "STOP " not in _no and "LOCAL-slip" not in _no, _no[:900])
    _ngit(_nv, "rm", "-q", "--cached", "my-notes/lokal.md")
    ok("notes: nor does a note with a slip that is taken out of git", _naudit(_nv)[2] == 0)
    _nput(_nv, {"my-notes/one.md": _nbad["my-notes/lokal.md"]}, add=True)
    _n3, _nl, _nrc, _no = _naudit(_nv)
    ok("notes: a slip stops a save alone", _nrc == 1
       and [k for k, v in _n3.items() if v == "error"] == [("my-notes/one.md", "LOCAL-slip")], _no[:900])
    _nv = _nvault()   # the slip in UTF-16, in the first save of the note (SHW-T83)
    _nput(_nv, {"my-notes/wide.md": ""})
    (_nv / "my-notes/wide.md").write_bytes(b"\xff\xfe" + _nbad["my-notes/lokal.md"].encode("utf-16-le"))
    _ngit(_nv, "add", "my-notes/wide.md")
    _n3, _nl, _nrc, _no = _naudit(_nv)
    ok("notes: a slip in a UTF-16 note stops a save", _nrc == 1
       and _nsev(_n3, "my-notes/wide.md", "LOCAL-slip") == "error", _no[:900])
    _nv = _nvault()
    _nput(_nv, _nbad, add=True)
    _nput(_nv, dict.fromkeys(_nbad, "---\nprivacy: local\n---\n# A\n"))
    _n3, _nl, _nrc, _no = _naudit(_nv)
    ok("notes: a slip that was corrected in the file and not added again is an error", _nrc == 1
       and {p for p, r in _n3 if r == "LOCAL-slip"} == set(_nbad), _no[:900])
    _nagent = ("AGENTS.md", "01-Projects/p/AGENTS.md", "01-Projects/p/CLAUDE.md", _NGUIDE, "AI-Agent/skills/x/SKILL.md")
    for _nadd in (False, True):   # a file that an update brought is not in git yet
        _nv = _nvault()
        _nput(_nv, dict.fromkeys(_nagent, _NDUP), add=_nadd)
        _n4 = _nsoft(_nv, *((p, "R1-dup") for p in _nagent))
        ok(f"notes: a fault in a file that instructs, or that the release ships, is an error (staged: {_nadd})",
           _n4 == ["error"] * 5, _n4)

    # 4. what stops a save today still does
    _nv = _nvault()
    _nput(_nv, {"my-notes/held.md": "# A\n", "my-notes/k.md": _NBAD}, add=True)
    (_nv / "my-notes/k.md").rename(_nv / "my-notes/k2.md")
    _n5 = _nsoft(_nv, ("my-notes/k2.md", "SECRET-entropy"), ("my-notes/k2.md", "R1-dup"))
    ok("notes: a staged key that was renamed on the disk stops the save", _n5 == ["error", "warn"], _n5)
    _nv = _nvault()
    _nput(_nv, {"my-notes/held.md": "# A\n"}, add=True)
    _ngit(_nv, "commit", "-q", "-m", "held")
    _nput(_nv, {"my-notes/new.md": _NBAD})
    _nboth = (("my-notes/held.md", "SECRET-entropy"), ("my-notes/new.md", "SECRET-entropy"),
              ("my-notes/new.md", "R1-dup"))
    _n5 = _nsoft(_nv, *_nboth)
    ok("notes: a key in a note that git holds stops the save, staged or not", _n5 == ["error", "warn", "warn"], _n5)
    for _nname, _ntext in (("no manifest", ""), ("a broken manifest", "{"), ("an empty manifest", '{"files": {}}')):
        (_nv / "release_manifest.json").write_text(_ntext, encoding="utf-8")
        if not _ntext:
            (_nv / "release_manifest.json").unlink()
        ok(f"notes: with {_nname} each fault is an error", _nsoft(_nv, *_nboth) == ["error"] * 3)
    (_nv / "release_manifest.json").write_text('{"files": {"AGENTS.md": "x"}}', encoding="utf-8")
    (_nv / ".git/HEAD").unlink()
    _n6 = _nsoft(_nv, *_nboth)
    ok("notes: when git gives no answer, a key is an error and a fault of form stays a warning",
       _n6 == ["error", "error", "warn"], _n6)
    _shutil.rmtree(_nv / ".git", ignore_errors=True)
    ok("notes: so it is without a repository", _nsoft(_nv, *_nboth) == ["error", "error", "warn"])
    _none = [("error", "R1-dup", "my-notes/a.md", 1, "", "")]
    _nreal, _A.VAULT = _A.VAULT, _nv
    try:
        _n7 = [_A.note_faults(_none, {"markdown": {"faults_in_notes": v}})[0][0][0] for v in ("error", "warn")]
    finally:
        _A.VAULT = _nreal
    ok("notes: with the value `error` a fault of form is an error", _n7 == ["error", "warn"], _n7)
    _nask: list = []
    ok("notes: when git answers no question about the files, or only some, none is loose", _A._not_held(
        lambda *a: "" if "diff" in a else _nask.append(a) or ("n1.md\0" if len(_nask) == 1 else None),
        [f"n{i}.md" for i in range(150)]) == set() and len(_nask) == 2, _nask[:1])

    # 5. a header that does not parse and says local: the privacy step takes text and name out of the commit
    _nv = _nvault()
    _nput(_nv, {"my-notes/diary.md": "---\ntitle: Me: my year\nprivacy: local\n---\nmine alone\n"}, add=True)
    _nenv = dict(_lgenv, VAULT=str(_nv))
    _npl = _sp.run([_sys.executable, str(_P(_PL.__file__)), "--staged"], cwd=_nv, capture_output=True, text=True,
                   encoding="utf-8", errors="replace", env=_nenv, timeout=120, check=False)
    ok("notes: one with a broken header that says local stays on this machine", (_nv / "my-notes/diary.md").is_file()
       and "diary" not in _ngit(_nv, "ls-files"), (_npl.returncode, _npl.stdout[-400:], _npl.stderr[-400:]))

    # 6. a bare dollar sign (SHW-T84): a line for a member's note, still a refusal for the files that keep every error
    _nfix = "AI-Agent/vault-python AI-Agent/scripts/katex_escape.py --fix "
    _nhard = (_NGUIDE, "AI-Agent/x.md", "01-Projects/p/AGENTS.md")
    _nown = {"my-notes/one.md": "It cost $5.\n", "my-notes/two.md": "It cost $5.\nThen $6.\n",
             "my-notes/pair.md": "From $5 to $10.\n", "my-notes/head.md": '---\nprice: "$5"\n---\nText.\n'}
    _nv = _nvault()
    _nput(_nv, _nown, add=True)
    _n8, _nl, _nrc, _no = _naudit(_nv, ",katex")
    _n8_out = _no
    ok("notes: a bare dollar sign stops no save, and one line for each note says where it is", _nrc == 0 and [
        x.split(": ")[0] for x in sorted(_nl)] == ["NOTE my-notes/one.md:1", "NOTE my-notes/two.md:1"],
       (_nl, _no[:900]))
    ok("notes: the line says what the sign does and what to put before it",
       all("on the same line" in x and "formula" in x and "backslash" in x for x in _nl) and _nl != [], _nl)
    _nput(_nv, dict.fromkeys(_nhard, "It cost $5.\n")
          | {"my-notes/slip.md": "---\nprivacy: lokal\n---\nIt cost $5.\n"}, add=True)
    _n9, _nl, _nrc, _no = _naudit(_nv, ",katex")
    ok("notes: a bare dollar sign in a file that instructs, or that the release ships, stops the save", _nrc == 1 and
       {p for (p, r), s in _n9.items() if r == "KATX-dollar" and s == "error"} == set(_nhard), _n9)
    ok("notes: a slip in `privacy: local` beside a dollar sign stops the save",
       _n9.get(("my-notes/slip.md", "LOCAL-slip")) == "error" and "STOP my-notes/slip.md:2" in _no, _no[:900])
    ok("notes: without katex_escape.py on the disk no line names it, and the refusal says what to do",
       "katex_escape" not in _n8_out + _no and _no.count("put a backslash before the sign") >= 3, _no[:900])
    # the owner's vault: the value is `error` and the script is there
    _nv = _nvault()
    (_nv / "AI-Agent/config/release_profile.yaml").write_text(
        _NREL + "markdown:\n  faults_in_notes: error\n", encoding="utf-8")
    _nput(_nv, {"AI-Agent/scripts/katex_escape.py": ""} | _nown, add=True)
    _n9, _nl, _nrc, _no = _naudit(_nv, ",katex")
    ok("notes: with the value `error` the same note is refused, in the same words as before", _nrc == 1 and not _nl and
       "error\tKATX-dollar\tmy-notes/one.md:1\tkatex\tTR-0022: unescaped dollar sign in prose (column 9) - KaTeX "
       f"renders it as math - staged file: run {_nfix}my-notes/one.md\n" in _no, _no[-900:])

    # 7. many notes with a fault in one save
    _nform = [("warn", "R1-dup", f"n{i}.md", 3, "t", "lines 1,3") for i in range(25)]
    _nlong = _A.note_lines(_nform, {f[2] for f in _nform})
    ok("notes: a long list of lines is cut and says how many are left", len(_nlong) == 21
       and _nlong[-1].startswith("NOTE 5 more"), _nlong[-2:])
finally:
    for _r in _nroots:
        _shutil.rmtree(_r, ignore_errors=True)

# SHW-T110: in a release the audit names each skill and tool of the release's list that is gone, with the way back
_ML = "AI-Agent/skills/"
_MT = "AI-Agent/scripts/"
_MREL = _PROF.replace("mode: vault", "mode: release") % "[]"
_MADVICE = "update the map"
_mroots: list = []


def _mgit(root: _P, *a: str) -> str:
    who = ("-c", "user.name=t", "-c", "user.email=t@t.invalid")
    return _sp.run(["git", "-C", str(root), *who, *a], capture_output=True, text=True, encoding="utf-8",
                   errors="replace", env=_lgenv, check=True).stdout.strip()


def _msave(root: _P) -> None:
    _mgit(root, "add", "-A")
    _mgit(root, "commit", "-q", "-m", "save")


def _mtree(skills: int = 3, tools: int = 2, repo: bool = True, inside: str = "") -> _P:
    """A small release with a list: the skills a, b and it's, the tools t and u, a README beside the skills, and a
    skill and a script of the member's own. With `inside` the vault is that folder of a larger repository."""
    files = {f"{_ML}{s}/{f}": f"{s} {f}\n" for s in ("a", "b", "it's") for f in ("SKILL.md", "more.txt")}
    files |= {_ML + "README.md": "# Skills\n", _MT + "t.py": "x = 1\n", _MT + "u.py": "x = 2\n",
              _MT + "t-tests.py": "x = 3\n"}
    own = {_ML + "mine/SKILL.md": "mine\n", _MT + "mine.py": "x = 4\n"}
    counts = f"counters:\n  skills: {skills}\n  tools: {tools}\n"
    base = _tmp_vault(_MREL, {})
    _mroots.append(base)
    root = base / inside
    if inside:
        root.mkdir()
        (base / "AI-Agent").rename(root / "AI-Agent")
    for name, body in {**files, **own, "AI-Agent/schema/consumer-map.yaml": counts}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(body, encoding="utf-8")
    (root / "release_manifest.json").write_text(_json.dumps({"files": dict.fromkeys(files, "x")}), encoding="utf-8")
    if repo:
        _mgit(base, "init", "-q", "-b", "main")
        _msave(base)
    return root


def _maudit(root: _P) -> list:
    """(rule, place, message) of each row of consumer_drift."""
    env = dict(_lgenv, VAULT=str(root))
    r = _sp.run([_sys.executable, str(_P(_A.__file__)), "--no-cache", "--check", "consumer_drift", "--min", "info"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120, check=False)
    rows = [x.split("\t") for x in r.stdout.splitlines() if x.startswith(("error\t", "warn\t"))]
    trouble = [("Traceback", "", r.stderr[-400:])] if "Traceback" in r.stdout + r.stderr else []
    return [(x[1], x[2].rsplit(":", 1)[0], x[-1]) for x in rows] + trouble


def _mrow(kind: str, name: str, place: str, version: str = "HEAD") -> tuple:
    word = place.replace("'", "'\"'\"'")
    way = f"bring it back: `git checkout {version} -- '{word}'`" if version else (
        "the next update of Stratum brings it back")
    return ("CDRIFT-drift", place, f"the release's {kind} `{name}` is missing; {way}")


def _mskill(name: str, version: str = "HEAD") -> tuple:
    return _mrow("skill", name, _ML + name, version)


def _mtool(name: str, version: str = "HEAD") -> tuple:
    return _mrow("tool", name, _MT + name, version)


def _mcount(root: _P, key: str, said: int, real: int) -> tuple:
    return ("CDRIFT-drift", str(root / "AI-Agent/schema/consumer-map.yaml"),
            f"counter '{key}' map={said} reality={real} -- update the map in the same commit")


def _mback(root: _P, rows: list) -> list:
    """Run the command of each row as it is, by sh in the vault's folder, and give the audit's rows after it."""
    for row in rows:
        _sp.run(["sh", "-c", row[2].split("bring it back: `")[1].rstrip("`")], cwd=root, env=_lgenv, check=True,
                capture_output=True)
    return _maudit(root)


def _mrm(root: _P, *names: str) -> _P:
    for name in names:
        (_shutil.rmtree if (root / name).is_dir() else _os.remove)(root / name)
    return root


def _mold(root: _P) -> str:
    return _mgit(root, "rev-parse", "--short", "HEAD^")


def _mcase(name: str, root: _P, want: list, back: bool = True) -> None:
    """The audit gives exactly these rows; after their commands it gives none and the files are as they were saved."""
    got = _maudit(root)
    ok(f"T110: {name}", sorted(got) == sorted(want), got)
    if back and sorted(got) == sorted(want):
        ways = [x for x in got if "bring it back" in x[2]]
        after = _mback(root, ways)
        whole = all((root / x[1] / f).is_file() for x in ways for f in (("SKILL.md", "more.txt")
                    if x[1].startswith(_ML) else ("",)))
        ok(f"T110: {name}: the command brings it back", after == [x for x in want if x not in ways] and whole, after)


try:
    _mcase("a healthy release, with a README beside the skills, gives no row", _mtree(), [], back=False)
    _mcase("one folder gone, not saved", _mrm(_mtree(), _ML + "a"), [_mskill("a")])
    _m1 = _mrm(_mtree(), _ML + "a")
    _msave(_m1)
    _mcase("one folder gone and the deletion saved", _m1, [_mskill("a", _mold(_m1))])
    _m2 = _mrm(_mtree(repo=False), _ML + "a")
    _mcase("no repository, so no command", _m2, [_mskill("a", "")])
    _mgit(_m2, "init", "-q", "-b", "main")
    _msave(_m2)
    _mcase("a history that never held the skill, so no command", _m2, [_mskill("a", "")])
    _mcase("two folders gone", _mrm(_mtree(), _ML + "a", _ML + "b"), [_mskill("a"), _mskill("b")])

    # the map is wrong as well
    _m3 = _mrm(_mtree(skills=4), _ML + "a")
    _mcase("a folder gone and the map one too high", _m3, [_mskill("a"), _mcount(_m3, "skills", 4, 3)])
    _m4 = _mrm(_mtree(skills=2), _ML + "a")
    _mcase("a folder gone and the map set as the old advice said", _m4, [_mskill("a"), _mcount(_m4, "skills", 2, 3)])
    _m5 = _mtree(skills=4)
    _mcase("no folder gone and a wrong map", _m5, [_mcount(_m5, "skills", 4, 3)], back=False)

    # without a list the disk is counted, and the words are the old ones
    for _mk, _mprof in (("the owner's vault", _PROF % "[]"), ("a release without a list", _MREL)):
        _m6 = _mrm(_mtree(skills=4, tools=3), _ML + "a")
        (_m6 / "release_manifest.json").unlink()
        (_m6 / "AI-Agent/config/release_profile.yaml").write_text(_mprof, encoding="utf-8")
        _mwant = ("CDRIFT-drift", str(_m6 / "AI-Agent/schema/consumer-map.yaml"),
                  "counter 'skills' map=4 reality=3 -- update the map in the same commit")
        if _mprof == _MREL:
            _mcase(f"{_mk} keeps the old message", _m6, [_mwant], back=False)
        else:
            (_m6 / "progress-note.md").write_text("- 2026-01-01\n", encoding="utf-8")
            (_m6 / "AI-Agent/config/release_profile.yaml").write_text(
                _mprof.replace("live_doc: ''", "live_doc: ''\n  progress_note: progress-note.md"), encoding="utf-8")
            with (_m6 / "AI-Agent/schema/consumer-map.yaml").open("a", encoding="utf-8") as _mf:
                _mf.write("  progress: 1\n")
            _mcase(f"{_mk} keeps the old message", _m6, [_mwant], back=False)

    # the version must hold the skill's own file
    for _msaved in (True, False):
        _m7 = _mrm(_mtree(), _ML + "a/SKILL.md")
        _msave(_m7)
        _mver = _mold(_m7)
        _mrm(_m7, _ML + "a")
        if _msaved:
            _msave(_m7)
        _mcase(f"SKILL.md saved as deleted first, the rest later, {'saved' if _msaved else 'not saved'}", _m7,
               [_mskill("a", _mver)])
    _mreal = _A.git
    try:
        _manswer = {"log": "c0ffee\n", "rev-parse": "beef\n", "ls-tree": ""}
        _A.git = lambda *a: _manswer[a[0]]
        ok("T110: the parent of the deleting commit lacks the file, so no command",
           _A.missing_part("skill", "a", _ML + "a/SKILL.md", _ML + "a")[5] == _mskill("a", "")[2])
        _A.git = lambda *a: "x" if a[0] == "ls-tree" and a[1] == "beef" else _manswer[a[0]]
        ok("T110: the same answers with a parent that holds the file name it",
           _A.missing_part("skill", "a", _ML + "a/SKILL.md", _ML + "a")[5] == _mskill("a", "beef")[2])
    finally:
        _A.git = _mreal

    _mcase("the whole skills folder gone", _mrm(_mtree(), "AI-Agent/skills"), [_mskill(x) for x in ("a", "b", "it's")])

    # tools
    _mcase("a tool gone", _mrm(_mtree(), _MT + "t.py"), [_mtool("t.py")])
    _mcase("two tools gone", _mrm(_mtree(), _MT + "t.py", _MT + "u.py"), [_mtool("t.py"), _mtool("u.py")])
    _m8 = _mrm(_mtree(), _MT + "t.py")
    _msave(_m8)
    _mcase("a tool gone and the deletion saved", _m8, [_mtool("t.py", _mold(_m8))])
    _mcase("a script and a skill of the member's own gone", _mrm(_mtree(), _MT + "mine.py", _ML + "mine"), [],
           back=False)

    # odd places and names
    _mcase("a vault inside a larger repository", _mrm(_mtree(inside="vault"), _ML + "a"), [_mskill("a")])
    _m9 = _mrm(_mtree(inside="vault"), _ML + "a")
    _msave(_m9.parent)
    _mcase("the same with the deletion saved", _m9, [_mskill("a", _mold(_m9))])
    _mcase("a skill with a quote in its name", _mrm(_mtree(), _ML + "it's"), [_mskill("it's")])
    ok("T110: the advice of the old message stands in no row of a missing part",
       _MADVICE not in _A.missing_part("skill", "a", _ML + "a/SKILL.md", _ML + "a")[5])
finally:
    for _r in _mroots:
        _shutil.rmtree(_r, ignore_errors=True)

if GUARD:
    ok("guard: a connection of a started program is counted", GUARD.catches_child())
    ok("guard: nothing connected while the vocabulary is missing", not GUARD.requests, GUARD.requests)

# --- final summary (must be last) ---
force_utf8_stdio()   # a test's name or value may be Arabic, which a Windows console cannot print
for name, passed, got in R:
    print(("PASS" if passed else "FAIL"), name, "" if passed else f"-> {got}")
failed = [x for x in R if not x[1]]   # recomputed: tests appended after the first `failed` snapshot must count too
print(f"{len(R) - len(failed)}/{len(R)} passed")
_sys.exit(1 if failed else 0)
