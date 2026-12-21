"""Reads the raw data into pandas, with proper types and nothing else changed.

    from helpers.load import load_pull, load_survey
    data = load_pull()                  # the database, latest pull; load_pull("2026-12-14T090000Z") for a certain one
    data["page_visits"]
    survey = load_survey("t1")          # LimeSurvey, latest archive in limesurvey/t1_<survey id>/
    survey["responses"], survey["codebook"]

Times are in UTC. In the database tables `module` is the module's name ('pohl', ...) beside module_id; users has no
usernames, they never leave the server; user_id links the other tables to users.id. The survey part is below
load_pull().
"""

import html
import json
import os
import re
import unicodedata
import warnings
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pandas as pd

# INTERAPT_DATA_DIR points the scripts at other data, e.g. made-up data for a test.
DATA_DIR = Path(os.environ.get("INTERAPT_DATA_DIR") or Path(__file__).resolve().parents[1] / "interapt-data")
RAW_DIR = DATA_DIR / "raw"
DATABASE_DIR = RAW_DIR / "database"         # pull.py: <time in UTC>/<table>.jsonl
LIMESURVEY_DIR = RAW_DIR / "limesurvey"     # by hand: <label>_<survey id>/<any name>.lsa, e.g. t1_925571/

# The tables' columns (interapt-portal/api/schema.sql) and how to read them. Needed for tables that are still empty,
# and because the files hold times, decimals and JSON as text. A column missing here is kept as it comes.
COLUMNS = {
    "modules": {"id": "int", "name": "text", "created_at": "time"},
    "users": {
        "id": "int", "cohort": "text", "codename": "text", "consent_at": "time", "created_at": "time",
        "last_active": "time",
    },
    "page_visits": {
        "id": "int", "user_id": "int", "module_id": "int", "route": "text", "subpage": "text", "query": "text",
        "duration_s": "float", "started_at": "time", "received_at": "time",
    },
    "question_attempts": {
        "id": "int", "user_id": "int", "module_id": "int", "kind": "text", "unit_id": "text", "question_id": "text",
        "attempt_no": "int", "is_correct": "bool", "points_awarded": "int", "max_points": "int", "answer": "json",
        "correct_answer": "json", "texts": "json", "answered_at": "time", "received_at": "time",
    },
    "effort_ratings": {
        "id": "int", "user_id": "int", "module_id": "int", "unit_id": "text", "rating": "int", "shown_at": "time",
        "answered_at": "time", "context": "json", "received_at": "time",
    },
    "mark_events": {
        "id": "int", "user_id": "int", "module_id": "int", "event_id": "text", "mark_id": "text", "action": "text",
        "kind": "text", "route": "text", "subpage": "text", "anchor": "json", "event_at": "time",
        "received_at": "time",
    },
    "glossary_views": {
        "id": "int", "user_id": "int", "module_id": "int", "event_id": "text", "term": "text", "source": "text",
        "searched": "bool", "resumed": "bool", "route": "text", "subpage": "text", "opened_at": "time",
        "duration_s": "float", "received_at": "time",
    },
}

CONVERT = {
    "int": lambda s: s.astype("Int64"),         # nullable: a rating without an answer stays missing, not 0 or NaN
    "float": lambda s: pd.to_numeric(s).astype("float64"),
    "bool": lambda s: s.astype("Int64").astype("boolean"),
    "text": lambda s: s.astype("string"),
    # DATETIME(3) has milliseconds, TIMESTAMP has none
    "time": lambda s: pd.to_datetime(s, utc=True, format="ISO8601"),
    "json": lambda s: s.map(lambda v: json.loads(v) if isinstance(v, str) else None).astype("object"),
}


def pulls(raw_dir: Path = DATABASE_DIR) -> list[str]:
    """The names of all pulls, oldest first."""
    return sorted(p.parent.name for p in Path(raw_dir).glob("[0-9]*/manifest.json"))


def load_pull(name: str | None = None, raw_dir: Path = DATABASE_DIR,
              exclude_users: list[int] | tuple[int, ...] = ()) -> dict[str, pd.DataFrame]:
    """All tables of one pull, by default the latest. exclude_users: user ids (mock and test accounts) dropped from
    every table here, so that nothing later sees them."""
    if name is None:
        names = pulls(raw_dir)
        if not names:
            raise FileNotFoundError(f"no pull in {raw_dir}: run pull.py first")
        name = names[-1]
    folder = Path(raw_dir) / name
    data = {table: _read_table(folder / f"{table}.jsonl", columns) for table, columns in COLUMNS.items()}

    excluded = {int(u) for u in exclude_users}
    for table, df in data.items():
        key = "id" if table == "users" else "user_id" if "user_id" in df else None
        if key and excluded:
            data[table] = df[~df[key].isin(excluded)].reset_index(drop=True)

    names_by_id = data["modules"].set_index("id")["name"]
    for table, df in data.items():
        if "module_id" in df:
            df.insert(df.columns.get_loc("module_id") + 1, "module", df["module_id"].map(names_by_id).astype("string"))
    return data


def _read_table(path: Path, columns: dict[str, str]) -> pd.DataFrame:
    with open(path, encoding="utf-8") as f:
        rows = [json.loads(line) for line in f]
    df = pd.DataFrame(rows, columns=None if rows else list(columns), dtype="object")
    for column, kind in columns.items():
        df[column] = CONVERT[kind](df[column])
    return df


# ── LimeSurvey ────────────────────────────────────────────────────────────────────────────────────────────────────
# A survey archive (.lsa, "Survey archive" in LimeSurvey's export menu) holds the survey's structure (.lss), the
# responses (.lsr) and the time spent per page (.lsi). The responses' columns are named after LimeSurvey's internal
# ids: up to LimeSurvey 6 survey, group and question (_925571X107056X1050957), from LimeSurvey 7 question and
# subquestion (Q1050957, Q1050958_S1050964, Q1035437_Cother; a ranking is one column with a JSON list). Both are
# read; the structure turns them into the question codes (CodeB, KIM_KIM1, ...), so a changed question text or a
# LimeSurvey update doesn't change a column. A question never shown has no value (NA); an unticked box in a multiple
# choice that was shown is False.

SURVEY_TIMEZONE = "Europe/Berlin"   # LimeSurvey stores its server's local time: converted to UTC like the database

# The personal code's parts, as the login page builds it (interapt-portal/login/codename.js): 2 letters, the birth
# month in two digits, 1 letter. Umlauts lose their dots (Ö → O), ß counts as S.
CODE_PARTS = ["CodeA_SQ001", "CodeB", "CodeC_codeC"]

META_COLUMNS = {
    "id": "int", "submitdate": "time", "lastpage": "int", "startlanguage": "text", "seed": "text",
    "startdate": "time", "datestamp": "time", "token": "text", "refurl": "text", "ipaddr": "text",
}

# How each LimeSurvey question type is stored. Types with answer options (L, !, O, F, H, R) get their kind from the
# options, see _option_kind().
TYPE_KIND = {
    "5": "int", "A": "int", "B": "int", "C": "category", "E": "category", "G": "category", "Y": "category",
    "I": "category", "M": "bool", "P": "bool", "N": "float", "K": "float", ":": "float", ";": "text",
    "S": "text", "T": "text", "U": "text", "Q": "text", "D": "time", "*": "text",
}


def survey_exports(raw_dir: Path = LIMESURVEY_DIR) -> dict[str, list[str]]:
    """The archives per survey folder (<label>_<survey id>), oldest export first. The order comes from the time the
    archive was made (stored in it), not from the file name, so a downloaded file can keep its name."""
    folders = sorted(p for p in Path(raw_dir).glob("*") if p.is_dir() and re.fullmatch(r"[^_]+_\d+", p.name))
    exports = {f.name: sorted(f.glob("*.lsa"), key=lambda p: (_export_time(p), p.name)) for f in folders}
    return {name: [p.name for p in paths] for name, paths in exports.items() if paths}


def _export_time(path: Path) -> tuple:
    """When LimeSurvey made the archive (its server's local time), from the entries' dates in the zip."""
    try:
        with zipfile.ZipFile(path) as archive:
            return max(info.date_time for info in archive.infolist())
    except (zipfile.BadZipFile, ValueError):
        return ()


def load_survey(survey: str | None = None, export: str | None = None,
                raw_dir: Path = LIMESURVEY_DIR) -> dict[str, object]:
    """One survey's latest export (or the one named). survey: its label ("t1"), its id ("925571") or its folder
    ("t1_925571"); may be left out while there is only one survey.

    responses: one row per response; meta columns (id, submitdate, ...), `complete`, `codename` (the full code, NA
        while a part is missing) and `codename_prefix` (its first four characters, without the birthplace), the
        answers by question code (subquestions as CODE_SUB), and the seconds spent per page (time_*).
    codebook: one row per column of responses: question code, group, type, kind, texts, the condition under which it
        was shown (relevance), whether it is switched off in the survey and so never shown (off), answer labels.
    info: the survey's label, id, title, settings that matter for the analysis, and the file.
    """
    exports = survey_exports(raw_dir)
    if not exports:
        raise FileNotFoundError(f"no survey archive in {raw_dir}: put the .lsa into {raw_dir}/<label>_<survey id>/, "
                                "e.g. t1_925571/")
    folders = list(exports) if survey is None else [
        f for f in exports if survey in (f, *f.split("_", 1))]
    if len(folders) != 1:
        found = "none" if not folders else ", ".join(folders)
        raise ValueError(f"load_survey({survey!r}): {found} of {', '.join(exports)} fit; name one of them")
    folder = folders[0]
    label, survey_id = folder.split("_", 1)
    path = Path(raw_dir) / folder / (export or exports[folder][-1])

    with zipfile.ZipFile(path) as archive:
        def member(suffix):
            names = [n for n in archive.namelist() if n.endswith(suffix)]
            return ET.fromstring(archive.read(names[0])) if names else None
        structure, responses, timings = member(".lss"), member(".lsr"), member(".lsi")
        ids = {m.group(1) for n in archive.namelist() if (m := re.fullmatch(r"survey_(\d+)\.lss", n))}
    if structure is None or responses is None:
        raise ValueError(f"{path} is not a survey archive: it needs an .lss and an .lsr")
    if ids != {survey_id}:
        raise ValueError(f"{path} is the archive of survey {', '.join(ids) or '?'}, not of {survey_id}: wrong folder?")

    tables = {section.tag: _xml_rows(section) for section in structure if section.find("rows") is not None}
    survey = tables["surveys"][0]
    language = survey["language"]
    specs = _column_specs(tables, language)

    raw_rows = _xml_rows(responses.find("responses"))
    header = responses.find("responses/fields")
    present = {f.text for f in header} if header is not None else set()
    present |= {field for row in raw_rows for field in row}
    for spec in specs:                                  # the name this archive uses: LimeSurvey 7's, or the old one
        if spec.get("new") in present or spec.get("ranking") in present:
            spec["field"] = spec["new"]
    _split_rankings(raw_rows, specs)
    known = {spec["field"] for spec in specs} | {spec.get("ranking") for spec in specs} | set(META_COLUMNS)
    unknown = sorted(present - known - {"quota_exit"})
    if unknown:
        warnings.warn(f"{path.name}: {len(unknown)} column(s) not in the survey's structure, kept under their raw "
                      f"names ({', '.join(unknown[:5])}{', ...' if len(unknown) > 5 else ''}): a new LimeSurvey "
                      "naming? See _column_specs() in helpers/load.py", stacklevel=2)
    specs += [{"field": f, "column": f, "kind": "text", "type": "?"} for f in unknown]

    meta = [c for c in META_COLUMNS if any(c in row for row in raw_rows) or c in ("id", "submitdate")]
    df = pd.DataFrame(raw_rows, columns=[*meta, *(s["field"] for s in specs)], dtype="object")
    codes = _codename(df, {s["column"]: s["field"] for s in specs})
    complete = df["submitdate"].notna() & (df["submitdate"] != "")
    for column in meta:
        df[column] = _convert(df[column], META_COLUMNS[column], {})
    for spec in specs:
        df[spec["field"]] = _convert(df[spec["field"]], spec["kind"], spec.get("values", {}))
    df = df.rename(columns={s["field"]: s["column"] for s in specs})
    df = df[meta].assign(complete=complete.astype("boolean"), **codes).join(df[[s["column"] for s in specs]])

    if timings is not None:
        groups = {g["gid"]: g for g in tables["groups"]}
        group_names = {g["gid"]: g.get("group_name", "") for g in tables.get("group_l10ns", []) if g.get("language", language) == language}
        questions = {q["qid"]: q for q in tables["questions"]}
        section = next((e for e in timings.iter() if e.find("rows") is not None), None)
        times = pd.DataFrame(_xml_rows(section), dtype="object")
        if not times.empty:
            names = {c: _timing_name(c, groups, group_names, questions) for c in times.columns}
            times = times.rename(columns={c: n[0] for c, n in names.items()})
            times = times.apply(lambda s: pd.to_numeric(s, errors="coerce")).astype({"id": "Int64"})
            df = df.merge(times, on="id", how="left")
            specs += [{"column": column, "kind": "float", "type": "time", "group_order": page, "group": group,
                       "text": "seconds spent"} for column, page, group in names.values() if column != "id"]

    codebook = pd.DataFrame(
        [{k: s.get(k) for k in ("column", "question", "subquestion", "group_order", "group", "type", "kind", "text",
                                 "subtext", "relevance", "off", "mandatory", "labels", "field")} for s in specs]
    )
    info = {
        "label": label, "survey_id": survey_id, "title": next((s.get("surveyls_title") for s in tables.get("surveys_languagesettings", [])
                                               if s.get("surveyls_language") == language), None),
        "file": str(path), "anonymized": survey.get("anonymized") == "Y", "datestamp": survey.get("datestamp") == "Y",
        "unknown_columns": unknown, "timezone": SURVEY_TIMEZONE,
    }
    return {"responses": df, "codebook": codebook, "info": info}


def _xml_rows(section) -> list[dict[str, str]]:
    """LimeSurvey's XML tables: <rows><row><column>value</column>…</row></rows>. A column left out is NULL."""
    rows = section.find("rows") if section is not None else None
    return [] if rows is None else [{cell.tag.lstrip("_"): cell.text or "" for cell in row} for row in rows]


def _plain(text: str | None) -> str:
    """Question texts without HTML."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def _column_specs(tables: dict, language: str) -> list[dict]:
    """One entry per column a response can have, in the survey's order."""
    def localised(name, key):
        return {r[key]: r for r in tables.get(name, []) if r.get("language", language) == language}

    sid = tables["surveys"][0]["sid"]
    groups = {g["gid"]: g for g in tables["groups"]}
    group_names = {gid: r.get("group_name", "") for gid, r in localised("group_l10ns", "gid").items()}
    texts = {qid: r.get("question", "") for qid, r in localised("question_l10ns", "qid").items()}
    answer_texts = {aid: r.get("answer", "") for aid, r in localised("answer_l10ns", "aid").items()}
    attributes = {}
    for a in tables.get("question_attributes", []):
        attributes.setdefault(a["qid"], {})[a["attribute"]] = a.get("value", "")

    order = lambda r: int(r.get("question_order") or 0)
    subquestions, options = {}, {}
    for s in sorted(tables.get("subquestions", []), key=order):
        subquestions.setdefault((s["parent_qid"], s.get("scale_id", "0")), []).append(s)
    for a in sorted(tables.get("answers", []), key=lambda r: int(r.get("sortorder") or 0)):
        options.setdefault((a["qid"], a.get("scale_id", "0")), []).append(
            (a["code"], _plain(answer_texts.get(a.get("aid"), a.get("answer", "")))))

    questions = sorted(tables["questions"], key=lambda q: (int(groups[q["gid"]]["group_order"]), order(q)))
    specs = []
    for q in questions:
        qid, title, kind_of = q["qid"], q["title"], q["type"]
        base = {
            "question": title, "group_order": int(groups[q["gid"]]["group_order"]), "group": group_names.get(q["gid"]),
            "type": kind_of, "text": _plain(texts.get(qid)), "relevance": q.get("relevance", ""),
            "mandatory": q.get("mandatory") == "Y",
            # switched off in LimeSurvey (condition 0 on the page or the question): never shown, never answered
            "off": _never(groups[q["gid"]].get("grelevance")) or _never(q.get("relevance")),
        }
        prefix = f"{sid}X{q['gid']}X{qid}"
        subs = subquestions.get((qid, "0"), [])
        sqid = {s["title"]: s["qid"] for scale in ("0", "1") for s in subquestions.get((qid, scale), [])}
        answers = options.get((qid, "0"), [])
        if kind_of == "R" and not answers:              # LimeSurvey 7: the items to rank are subquestions
            answers = [(s["title"], _plain(texts.get(s["qid"]))) for s in subs]
        kind, values = _option_kind(answers) if answers and kind_of in "L!OFHR" else (TYPE_KIND.get(kind_of, "text"), {})
        stored = lambda code: values[code] if code in values else int(code) if kind == "int" else code
        labels = {stored(code): label for code, label in answers} or None     # keyed by the value in responses

        def add(suffix, column, kind=kind, values=values, subquestion=None, subtext=None, labels=labels, new="",
                **extra):
            specs.append({**base, "field": prefix + suffix, "new": f"Q{qid}{new}", "column": column, "kind": kind,
                          "values": values, "subquestion": subquestion, "subtext": subtext, "labels": labels, **extra})

        if kind_of == "X":
            continue                                    # a text display, no answer
        elif kind_of == "R":                            # ranking: the option chosen for each rank
            limits = attributes.get(qid, {})            # max_subquestions: the most items one can rank
            ranks = int(limits.get("max_answers") or limits.get("max_subquestions") or len(answers))
            for rank in range(1, min(ranks, len(answers)) + 1):
                add(str(rank), f"{title}_{rank}", subquestion=str(rank), new=f"#{rank}", ranking=f"Q{qid}", rank=rank)
        elif kind_of in ";:":                           # array of texts or numbers: rows × columns
            for y in subs:
                for x in subquestions.get((qid, "1"), []):
                    add(f"{y['title']}_{x['title']}", f"{title}_{y['title']}_{x['title']}", subquestion=f"{y['title']}_{x['title']}",
                        new=f"_S{y['qid']}_S{x['qid']}")
        elif kind_of == "1":                            # dual scale
            for s in subs:
                for scale in ("0", "1"):
                    k, v = _option_kind(options.get((qid, scale), []))
                    add(f"{s['title']}#{scale}", f"{title}_{s['title']}_{scale}", k, v, s["title"],
                        _plain(texts.get(s["qid"])), dict(options.get((qid, scale), [])) or None,
                        new=f"_S{s['qid']}#{scale}")
        elif subs:
            for s in subs:
                add(s["title"], f"{title}_{s['title']}", subquestion=s["title"], subtext=_plain(texts.get(s["qid"])),
                    new=f"_S{s['qid']}", off=base["off"] or _never(s.get("relevance")))
                if kind_of == "P":
                    add(f"{s['title']}comment", f"{title}_{s['title']}_comment", "text", {}, s["title"],
                        new=f"_S{s['qid']}_Ccomment")
        else:
            add("", title)
        if q.get("other") == "Y":
            add("other", f"{title}_other", "text", {}, "other", None, None, new="_Cother")
            if kind_of == "P":
                add("othercomment", f"{title}_other_comment", "text", {}, "other", new="_Cothercomment")
        if kind_of == "O":
            add("comment", f"{title}_comment", "text", {}, "comment", new="_Ccomment")
    return specs


def _never(condition: str | None) -> bool:
    """A LimeSurvey condition that is never true: 0. Empty means always."""
    return (condition or "").strip() == "0"


def _split_rankings(raw_rows: list[dict], specs: list[dict]) -> None:
    """LimeSurvey 7 keeps a ranking in one column, a JSON list of the items in rank order (["LM", "PB"]); the old
    archives have a column per rank. Splits the list into those columns, so both read the same."""
    for spec in specs:
        if spec.get("rank") and spec["field"] == spec["new"]:
            for row in raw_rows:
                try:
                    ranked = json.loads(row.get(spec["ranking"]) or "[]")
                except json.JSONDecodeError:
                    ranked = []
                row[spec["field"]] = ranked[spec["rank"] - 1] if len(ranked) >= spec["rank"] else ""


def _option_kind(answers: list[tuple[str, str]]) -> tuple[str, dict]:
    """Numbers when the codes are numbers (1–6) or, failing that, the labels are (AO01 → 1); otherwise the codes."""
    def number(text):
        return int(text) if re.fullmatch(r"-?\d+", text.strip()) else None
    if answers and all(number(code) is not None for code, _ in answers):
        return "int", {}
    if answers and all(number(label) is not None for _, label in answers):
        return "int", {code: number(label) for code, label in answers}
    return "category", {}


def _convert(series: pd.Series, kind: str, values: dict) -> pd.Series:
    blank = series.isna() | (series == "")
    if kind == "bool":                                  # a ticked box is Y; shown and not ticked is ""
        return series.map({"Y": True, "": False}).astype("boolean")
    series = series.mask(blank)
    if values:
        series = series.map(values)
    if kind == "int":
        return pd.to_numeric(series).astype("Int64")
    if kind == "float":
        return pd.to_numeric(series).astype("float64")
    if kind == "time":
        local = pd.to_datetime(series, format="ISO8601")
        # the hour that occurs twice when the clocks go back counts as winter time: at most an hour off, one night a year
        return local.dt.tz_localize(SURVEY_TIMEZONE, ambiguous=False, nonexistent="shift_forward").dt.tz_convert("UTC")
    if kind == "category":
        return series.astype("category")
    return series.astype("string")


def _codename(df: pd.DataFrame, fields: dict[str, str]) -> dict[str, pd.Series]:
    """The personal code as the login page builds it; NA where a part is missing or malformed."""
    def letters(text):
        text = unicodedata.normalize("NFD", str(text).replace("ß", "s")).upper()
        return re.sub(r"[^A-Z]", "", text)

    def part(column, check):
        raw = df[fields[column]] if fields.get(column) in df else pd.Series(pd.NA, index=df.index, dtype="object")
        return raw.map(lambda v: check(v) if isinstance(v, str) and v.strip() else pd.NA).astype("string")

    mother = part(CODE_PARTS[0], lambda v: letters(v) if len(letters(v)) == 2 else pd.NA)
    month = part(CODE_PARTS[1], lambda v: v.strip().zfill(2) if v.strip().isdigit() and 1 <= int(v) <= 12 else pd.NA)
    place = part(CODE_PARTS[2], lambda v: letters(v)[:1] if letters(v) else pd.NA)
    prefix = mother + month
    return {"codename": prefix + place, "codename_prefix": prefix}


def _timing_name(column: str, groups: dict, group_names: dict, questions: dict[str, dict]) -> tuple[str, int | None, str | None]:
    """The timing columns' names (interviewtime → time_total, a page → time_p01, a question → time_CodeB), with the
    page number and the page's (group's) name for the codebook. Old names 925571X107056time / 925571X107056X1050957time,
    LimeSurvey 7's G107056time / Q1050957time."""
    column = column.lstrip("_")
    if column == "interviewtime":
        return "time_total", None, None
    old = re.fullmatch(r"\d+X(\d+)(?:X(\d+))?time", column)
    new = re.fullmatch(r"([GQ])(\d+)time", column)
    if old:
        gid, qid = old.groups()
    elif new:
        qid = new[2] if new[1] == "Q" else None
        gid = questions[qid]["gid"] if qid in questions else new[2] if new[1] == "G" else None
    else:
        return column, None, None
    page = int(groups[gid]["group_order"]) if gid in groups else None
    name = f"time_{questions[qid]['title'] if qid in questions else qid}" if qid else f"time_p{page or 0:02d}"
    return name, page, group_names.get(gid)
