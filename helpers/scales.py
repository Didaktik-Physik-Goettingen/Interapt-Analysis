"""Lernmodul vs. Praktikumsbuch, one score per person and scale: Rehfeldt, ICAP, CogLoad, KIM.

    from helpers.scales import select, scores, item_check, summary, comparison, plot
    chosen = select(survey["responses"])                # submitted only, all Versuche
    result = scores(chosen, survey["codebook"])         # one row per response and scale
    summary(result); comparison(result); plot(result, survey["codebook"])

Each person answered the items of one side only, the one named in `Lernmodul` (LM or S, the Praktikumsbuch). Their
score on a scale is the mean of the scale's items they answered, reversed items turned round first; with fewer than
half of the items answered there is no score. Items switched off in the survey (never shown) are left out. The scales have different ranges (1–6, 0–10, 0–4), so each has a
panel of its own. Used in analysis.ipynb.
"""

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats

GROUPS = {"LM": "Lernmodul", "S": "Praktikumsbuch"}     # the answers to `Lernmodul`, in the figures' order

# Per scale the questions (LimeSurvey's codes) on each side, and the items to reverse, by subquestion code: the
# same on both sides. Turning round maps x to low + high - x, from the answer labels in the codebook.
SCALES = {
    # Lernertrag (4 items) and Unterstützung durch das Material (10 items), together; all worded positively.
    # In t1 the pages with the Unterstützung items are switched off: only Lernertrag is asked.
    "Rehfeldt": {"LM": ["RehfeldtExp", "RehfeldtSkript"], "S": ["PBRefehldtExp", "PBRehfeldtSkript"],
                 "reversed": []},
    # Higher = more engaged. SQ001 (worked through without notes: passive) is reversed. The two interactive items
    # (ICAPInteraktiv…) are left out: they were shown only to those who worked with others.
    "ICAP": {"LM": ["ICAPBasisLM"], "S": ["ICAPBasisPB"], "reversed": ["SQ001"]},
    # Higher = more load. SQ001–003 intrinsic, SQ004–006 extraneous load (both read as load), SQ007–010 germane
    # (understanding improved): reversed.
    "CogLoad": {"LM": ["CogLoadLM"], "S": ["CogLoadPB"], "reversed": ["SQ007", "SQ008", "SQ009", "SQ010"]},
    # Intrinsic motivation. KIM10–12 (pressure, tension) are reversed; in t1 they are switched off.
    "KIM": {"LM": ["KIM"], "S": ["PBKIM"], "reversed": ["KIM10", "KIM11", "KIM12"]},
}

COLORS = {"Lernmodul": "#257de0", "Praktikumsbuch": "#f47230"}
INK, INK_SECONDARY, GRID = "#191919", "#666666", "#e6e6e6"


def select(responses: pd.DataFrame, submitted_only: bool = True, versuch: str | None = None) -> pd.DataFrame:
    """The responses to use. submitted_only as in the dashboard; versuch: None for all, or "Pohl" / "KrslP"."""
    if submitted_only:
        responses = responses[responses["complete"].fillna(False)]
    if versuch:
        responses = responses[responses["Versuch"] == versuch]
    return responses


def scale_items(scale: str, side: str, codebook: pd.DataFrame) -> pd.DataFrame:
    """The scale's items on one side that the survey asks: column, subquestion, reversed, low and high end of the
    answers. Items switched off in the survey are left out."""
    spec = SCALES[scale]
    items = codebook[codebook["question"].isin(spec[side])].copy()
    missing = set(spec["reversed"]) - set(items["subquestion"])     # a typo, not an item switched off
    if "off" in items:
        items = items[~items["off"].fillna(False).astype(bool)]
    if missing or items.empty:
        raise KeyError(f"{scale}, {side}: {', '.join(sorted(missing)) or 'no items asked'} not in the survey")
    items["reversed"] = items["subquestion"].isin(spec["reversed"])
    items["low"] = items["labels"].map(min)
    items["high"] = items["labels"].map(max)
    return items[["column", "question", "subquestion", "reversed", "low", "high"]].reset_index(drop=True)


def item_values(scale: str, side: str, responses: pd.DataFrame, codebook: pd.DataFrame) -> pd.DataFrame:
    """One row per response, one column per item, reversed items turned round."""
    items = scale_items(scale, side, codebook)
    values = responses[items["column"]].astype("Float64")
    for _, item in items[items["reversed"]].iterrows():
        values[item["column"]] = item["low"] + item["high"] - values[item["column"]]
    return values


def scores(responses: pd.DataFrame, codebook: pd.DataFrame, min_share: float = 0.5) -> pd.DataFrame:
    """One row per response and scale: id, group, scale, score, items answered, items in the scale. A score needs at
    least min_share of the scale's items answered."""
    rows = []
    for scale in SCALES:
        for side, group in GROUPS.items():
            chosen = responses[responses["Lernmodul"] == side]
            values = item_values(scale, side, chosen, codebook)
            answered = values.notna().sum(axis=1)
            rows.append(pd.DataFrame({
                "id": chosen["id"], "group": group, "scale": scale,
                "score": values.mean(axis=1, skipna=True).where(answered >= min_share * values.shape[1]),
                "answered": answered, "items": values.shape[1],
            }))
    out = pd.concat(rows, ignore_index=True)
    out["group"] = pd.Categorical(out["group"], list(GROUPS.values()))
    out["scale"] = pd.Categorical(out["scale"], list(SCALES))
    return out


def cronbach_alpha(values: pd.DataFrame) -> float:
    """Over the responses that answered every item; NaN with fewer than 3 of them."""
    complete = values.dropna().astype(float)
    k = complete.shape[1]
    if len(complete) < 3 or k < 2:
        return np.nan
    return k / (k - 1) * (1 - complete.var(ddof=1).sum() / complete.sum(axis=1).var(ddof=1))


def item_check(scale: str, responses: pd.DataFrame, codebook: pd.DataFrame) -> tuple[float, pd.DataFrame]:
    """Cronbach's alpha of the scale and, per item, its correlation with the mean of the other items, both sides
    pooled (the items are the same). A clearly negative correlation is the sign of an item reversed wrongly, or
    not reversed."""
    sides = []
    for side in GROUPS:
        values = item_values(scale, side, responses[responses["Lernmodul"] == side], codebook)
        items = scale_items(scale, side, codebook)
        sides.append(values.set_axis(items["subquestion"].to_list(), axis=1))
    pooled = pd.concat(sides).astype(float)
    reversed_ = set(SCALES[scale]["reversed"])
    table = pd.DataFrame({
        "reversed": [item in reversed_ for item in pooled],
        "n": pooled.notna().sum().to_list(),
        "item-total r": [pooled[item].corr(pooled.drop(columns=item).mean(axis=1)) for item in pooled],
    }, index=pooled.columns)
    return cronbach_alpha(pooled), table


def describe(values: pd.Series) -> dict:
    """n, mean, SD, median, quartiles and the 95 % confidence interval of the mean."""
    values = values.dropna().astype(float)
    n = len(values)
    half = stats.t.ppf(0.975, n - 1) * values.std(ddof=1) / np.sqrt(n) if n > 1 else np.nan
    return {"n": n, "mean": values.mean(), "SD": values.std(ddof=1), "median": values.median(),
            "Q1": values.quantile(0.25), "Q3": values.quantile(0.75),
            "CI low": values.mean() - half, "CI high": values.mean() + half}


def summary(result: pd.DataFrame) -> pd.DataFrame:
    """describe() per scale and group."""
    return pd.DataFrame([
        {"scale": scale, "group": group, **describe(part["score"])}
        for (scale, group), part in result.groupby(["scale", "group"], observed=False)
    ]).set_index(["scale", "group"])


def compare(lm: pd.Series, pb: pd.Series) -> dict:
    """Welch's t-test (doesn't assume equal variances: the groups differ in size a lot), Mann-Whitney U (doesn't
    assume normal scores) and Hedges' g (> 0: the Lernmodul scores higher)."""
    lm, pb = lm.dropna().astype(float), pb.dropna().astype(float)
    n1, n2 = len(lm), len(pb)
    out = {"n LM": n1, "n PB": n2, "difference": lm.mean() - pb.mean() if n1 and n2 else np.nan,
           "t": np.nan, "p (Welch)": np.nan, "p (Mann-Whitney)": np.nan, "Hedges' g": np.nan}
    if n1 >= 2 and n2 >= 2:
        welch = stats.ttest_ind(lm, pb, equal_var=False)
        out["t"], out["p (Welch)"] = welch.statistic, welch.pvalue
        pooled_sd = np.sqrt(((n1 - 1) * lm.var(ddof=1) + (n2 - 1) * pb.var(ddof=1)) / (n1 + n2 - 2))
        if pooled_sd > 0:
            out["Hedges' g"] = (lm.mean() - pb.mean()) / pooled_sd * (1 - 3 / (4 * (n1 + n2) - 9))
    if n1 >= 1 and n2 >= 1:
        out["p (Mann-Whitney)"] = stats.mannwhitneyu(lm, pb, alternative="two-sided").pvalue
    return out


def comparison(result: pd.DataFrame) -> pd.DataFrame:
    """compare() per scale. Four scales mean four tests: one of them comes out below p = .05 by chance with a
    probability of about 19 %, even without any difference."""
    return pd.DataFrame([
        {"scale": scale, **compare(part.loc[part["group"] == GROUPS["LM"], "score"],
                                   part.loc[part["group"] == GROUPS["S"], "score"])}
        for scale, part in result.groupby("scale", observed=False)
    ]).set_index("scale")


def plot(result: pd.DataFrame, codebook: pd.DataFrame) -> plt.Figure:
    """One panel per scale: a box per group (median, quartiles, whiskers up to 1.5 × the box's height), each person
    a point on it."""
    groups = list(GROUPS.values())
    tests = comparison(result)
    fig, axes = plt.subplots(1, len(SCALES), figsize=(3.2 * len(SCALES), 4.6), layout="constrained")
    rng = np.random.default_rng(0)      # the same jitter every time
    for ax, scale in zip(np.atleast_1d(axes), SCALES):
        items = scale_items(scale, "LM", codebook)
        low, high = items["low"].min(), items["high"].max()
        counts = []
        for x, group in enumerate(groups):
            values = result.loc[(result["scale"] == scale) & (result["group"] == group), "score"].dropna()
            values = values.astype(float).to_numpy()
            counts.append(len(values))
            if not len(values):
                continue
            ax.boxplot(values, positions=[x], widths=0.5, showfliers=False, patch_artist=True, zorder=2,
                       boxprops={"facecolor": COLORS[group] + "26", "edgecolor": COLORS[group], "linewidth": 1.5},
                       medianprops={"color": INK, "linewidth": 2},
                       whiskerprops={"color": COLORS[group], "linewidth": 1.5},
                       capprops={"color": COLORS[group], "linewidth": 1.5})
            ax.scatter(x + rng.uniform(-0.15, 0.15, len(values)), values, s=30, color=COLORS[group], alpha=0.75,
                       edgecolor="white", linewidth=1, zorder=3)
        ax.set_xticks(range(len(groups)), [f"{g}\nn = {n}" for g, n in zip(groups, counts)])
        ax.set_xlim(-0.6, len(groups) - 0.4)
        ax.set_ylim(low - 0.04 * (high - low), high + 0.04 * (high - low))
        ax.set_yticks(range(int(low), int(high) + 1, 2 if high - low > 6 else 1))
        ax.grid(axis="y", color=GRID, linewidth=0.8, zorder=0)
        ax.tick_params(colors=INK_SECONDARY, length=0)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(INK_SECONDARY)
        g, p = tests.loc[scale, "Hedges' g"], tests.loc[scale, "p (Welch)"]
        detail = f"g = {g:.2f}, p = {p:.3f} (Welch)" if pd.notna(p) else "too few for a test"
        n_items, n_reversed = len(items), int(items["reversed"].sum())
        ax.set_title(f"{scale}\n", loc="left", fontsize=12, fontweight="bold", color=INK)
        ax.text(0, 1.02, f"{n_items} items" + (f", {n_reversed} reversed" if n_reversed else "") + f"; {detail}",
                transform=ax.transAxes, fontsize=8, color=INK_SECONDARY)
    fig.supylabel("score (mean of the items)", color=INK_SECONDARY, fontsize=10)
    fig.supxlabel("points: one person each · box: median and quartiles · whiskers: up to 1.5 × the box's height",
                  x=0.99, ha="right", fontsize=8, color=INK_SECONDARY)
    return fig
