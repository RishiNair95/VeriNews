"""Media ratings: the Left / Lean Left / Center / Lean Right / Right / Unrated rating of each outlet.

Public and read-only for readers. The site's editor (VERINEWS_EDITOR=1 in secrets or the environment)
also gets the review table: approve AI suggestions, change a rating, add an outlet.
"""
from __future__ import annotations

import streamlit as st

from news_compare.leans import LEAN_LABELS, LEANS, LeanTable, editing, outlet_key
from views import ui
from views.common import editor_mode

st.set_page_config(page_title="VeriNews · Media ratings")
DOT = {"left": "🟦", "lean_left": "🟦", "center": "🟪", "lean_right": "🟥", "right": "🟥", "unknown": "⬜"}
STATUS = {"you": "Reviewed by the editor", "claude-review": "Reviewed by Claude for the editor"}


def status_of(e) -> str:
    if e.status == "draft":
        return "AI suggestion, not reviewed"
    return STATUS.get(e.source, "Reviewed")


ui.page_header("Media ratings", kicker="How outlets are placed",
               sub="Every outlet's overall editorial lean, as used for the Left / Center / Right columns. A rating "
                   "describes the outlet, never a single article, and is judged within the outlet's own country.")

table = LeanTable()
entries = table.entries
counts = {k: sum(1 for e in entries.values() if e.lean == k) for k in LEANS}
n_draft = sum(1 for e in entries.values() if e.status == "draft")
boxes = [("Outlets", len(entries)), ("Left / Lean Left", counts["left"] + counts["lean_left"]),
         ("Center", counts["center"]), ("Lean Right / Right", counts["lean_right"] + counts["right"]),
         ("Unrated", counts["unknown"])]
cols = st.columns(len(boxes))
for c, (k, v) in zip(cols, boxes):
    c.markdown(f"<div class='vn-stat'><div class='k'>{k}</div><div class='v'>{v}</div></div>", unsafe_allow_html=True)
st.write("")

with st.expander("How these ratings are made", icon=":material/help:"):
    st.markdown(
        "- **Five ratings plus Unrated.** Left and Lean Left go in the *From the Left* column, Center in *From the "
        "Center*, Lean Right and Right in *From the Right*.\n"
        "- **Outlets, not articles.** An outlet's rating doesn't say anything about a particular article.\n"
        "- **Within each country.** Indian *left* and US *left* aren't the same thing, so an outlet is rated "
        "against its own country's politics.\n"
        "- **Unrated on purpose** for state-run media and government bodies, press-release services, aggregators, "
        "specialist sites (tech, sport, entertainment, trade press), small local outlets without a known editorial "
        "record, and outlets whose lean is unclear or disputed. Their articles still appear, under *Unrated*.\n"
        "- **Where ratings come from.** When a new outlet appears, an AI model (Google Gemini) suggests a rating "
        "and a one-line reason, and may only place an outlet on a side (Center included) when it can point to a "
        f"known editorial record. Suggestions show with a dashed border and a * until they're reviewed; "
        f"{n_draft} are waiting for review right now. Reviewed ratings were checked by the site's editor "
        "(or by Claude, an AI assistant, on the editor's behalf).\n"
        "- **They can be wrong.** These are editorial judgements. If you think one is wrong, "
        f"[open an issue on GitHub]({ui.REPO_URL}/issues) with your reasoning.")

f1, f3 = st.columns([3, 1], vertical_alignment="bottom")
q = f1.text_input("Find an outlet", placeholder="e.g. The Hindu", icon=":material/search:",
                  label_visibility="collapsed").strip().lower()
status = f3.selectbox("Status", ["Any status", "Reviewed", "AI suggestions"], key="r_status",
                      label_visibility="collapsed", icon=":material/filter_list:")
pick = st.pills("Rating", [k for k in LEANS], format_func=LEAN_LABELS.get, selection_mode="multi", key="r_pick",
                label_visibility="collapsed", width="stretch")

rows = []
for k, e in sorted(entries.items(), key=lambda kv: kv[1].name.lower()):
    if q and q not in k:
        continue
    if pick and e.lean not in pick:
        continue
    if status == "Reviewed" and e.status == "draft" or status == "AI suggestions" and e.status != "draft":
        continue
    rows.append({"Outlet": e.name, "Rating": f"{DOT[e.lean]} {LEAN_LABELS[e.lean]}", "Country": e.country,
                 "Why": e.reason, "Status": status_of(e), "Updated": e.updated})
st.caption(f"{len(rows)} of {len(entries)} outlets")
st.dataframe(rows, hide_index=True, width="stretch", height=min(600, 38 + 35 * max(len(rows), 1)),
             column_config={"Outlet": st.column_config.TextColumn(width="medium", pinned=True),
                            "Rating": st.column_config.TextColumn(width=120),
                            "Country": st.column_config.TextColumn(width="small"),
                            "Why": st.column_config.TextColumn(width="large"),
                            "Status": st.column_config.TextColumn(width="medium"),
                            "Updated": st.column_config.TextColumn(width="small")})
st.download_button("Download all ratings (JSON)", table.path.read_bytes() if table.path.exists() else b"{}",
                   file_name="outlet_ratings.json", mime="application/json", icon=":material/download:")


# ---------------- editor ----------------
def editor() -> None:
    lean_names = [LEAN_LABELS[x] for x in LEANS]
    by_name = {v: k for k, v in LEAN_LABELS.items()}
    st.markdown("Changing a rating or its reason marks it **reviewed by the editor**. Ticking *Approved* accepts "
                "the rating as it is. Set **Unrated** for outlets that shouldn't be placed on a side.")
    e1, e2 = st.columns([2, 3])
    only = e1.segmented_control("Show", ["Drafts", "Approved", "All"], key="ed_only",
                                default="Drafts" if n_draft else "All") or "All"
    eq = e2.text_input("Find", key="ed_q", placeholder="e.g. Hindu").strip().lower()
    keys = [k for k, e in sorted(entries.items(), key=lambda kv: kv[1].name.lower())
            if (only == "All" or (only == "Drafts") == (e.status == "draft")) and (not eq or eq in k)]
    erows = [{"key": k, "Outlet": entries[k].name, "Lean": LEAN_LABELS[entries[k].lean],
              "Approved": entries[k].status == "approved", "Country": entries[k].country,
              "Why": entries[k].reason, "Source": entries[k].source} for k in keys]
    if not erows:
        st.info("Nothing to review here.")
    else:
        edited = st.data_editor(
            erows, hide_index=True, width="stretch", key=f"lean_editor_{only}_{eq}",
            column_order=["Outlet", "Lean", "Approved", "Country", "Why", "Source"],
            column_config={"Lean": st.column_config.SelectboxColumn(options=lean_names, required=True),
                           "Approved": st.column_config.CheckboxColumn(help="Tick to approve the rating as it is."),
                           "Why": st.column_config.TextColumn(width="large"),
                           "Outlet": st.column_config.TextColumn(disabled=True),
                           "Source": st.column_config.TextColumn(disabled=True)})
        changes = []
        for old, new in zip(erows, edited):
            lean = by_name.get(new["Lean"], "unknown")
            if (lean, new["Approved"], new["Country"], new["Why"]) == \
                    (by_name[old["Lean"]], old["Approved"], old["Country"], old["Why"]):
                continue
            e = entries[old["key"]]
            you = lean != e.lean or new["Why"] != e.reason
            # Editing the rating or reason is the editor's judgement; ticking Approved keeps the source.
            changes.append((e.name, lean, "approved" if (new["Approved"] or you) else "draft",
                            new["Why"], new["Country"], "you" if you else e.source))
        b1, b2, _ = st.columns([1, 1, 2])
        if b1.button(f"Save {ui.n(len(changes), 'change')}", type="primary", disabled=not changes):
            with editing() as t:
                for name, lean, stt, why, country, src in changes:
                    t.set(name, lean, status=stt, reason=why, country=country, source=src)
            st.toast("Saved.", icon=":material/check:")
            st.rerun()
        if only == "Drafts" and b2.button(f"Approve all {len(erows)} shown",
                                          help="Accept every draft in this list as it is."):
            with editing() as t:
                for r in erows:
                    e = t.get(r["Outlet"])
                    if e is not None and e.status == "draft":
                        t.set(e.name, e.lean, status="approved", reason=e.reason, country=e.country, source=e.source)
            st.rerun()

    with st.form("add_outlet", clear_on_submit=True):
        st.markdown("**Add or change an outlet by name**")
        a1, a2, a3 = st.columns([3, 2, 2])
        name = a1.text_input("Outlet name (as shown on the news pages)")
        lean = a2.selectbox("Rating", lean_names, index=2)
        country = a3.text_input("Country", value="India")
        why = st.text_input("Why (optional)")
        if st.form_submit_button("Save outlet"):
            if not name.strip():
                st.error("Enter the outlet's name.")
            else:
                with editing() as t:
                    t.set(name.strip(), by_name[lean], status="approved", reason=why, country=country)
                st.toast(f"Saved {name.strip()} as {lean}.", icon=":material/check:")
    st.caption(f"Stored in `data/{table.path.name}`. Names ignore case: “{outlet_key('The Hindu')}” matches "
               "“The Hindu”.")


st.write("")
if editor_mode():
    with st.expander(f"Editor: review and edit ratings ({n_draft} waiting)", icon=":material/edit:",
                     expanded=bool(n_draft)):
        editor()
