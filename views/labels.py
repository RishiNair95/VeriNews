"""Outlet labels: review, approve and edit the Left / Center / Right table behind Balanced news."""
from __future__ import annotations

import streamlit as st

from news_compare.leans import LEAN_LABELS, LEANS, LeanTable, outlet_key

st.title("🏷️ Outlet labels")
st.caption("The Left / Center / Right label for each outlet. These labels decide which column an outlet's "
           "articles go in on **Balanced news**. They describe an outlet's overall editorial lean within its "
           "own country, not any single article.")

table = LeanTable()
entries = table.entries
n_draft = sum(1 for e in entries.values() if e.status == "draft")
m1, m2, m3, m4 = st.columns(4)
m1.metric("Outlets labelled", len(entries))
m2.metric("Approved by you", sum(1 for e in entries.values() if e.status == "approved" and e.source == "you"))
m3.metric("Reviewed by Claude", sum(1 for e in entries.values()
                                    if e.status == "approved" and e.source == "claude-review"),
          help="Reviewed and approved by Claude on your behalf. Change any of them here; your edit wins.")
m4.metric("AI drafts to review", n_draft)

st.markdown("**AI drafts** were suggested by Gemini the first time an outlet appeared. They can be wrong, "
            "especially for smaller or regional outlets, so they're marked *draft* everywhere until you "
            "approve or change them. Changing an outlet's lean here marks it approved. Set **Unrated** for "
            "outlets that shouldn't be placed on a side, such as government bodies, wires or aggregators.")

f1, f2 = st.columns([2, 3])
only = f1.segmented_control("Show", ["Drafts", "Approved", "All"], default="Drafts" if n_draft else "All") or "All"
q = f2.text_input("Find an outlet", placeholder="e.g. Hindu").strip().lower()

lean_names = [LEAN_LABELS[x] for x in LEANS]
by_name = {v: k for k, v in LEAN_LABELS.items()}
keys = [k for k, e in sorted(entries.items(), key=lambda kv: kv[1].name.lower())
        if (only == "All" or (only == "Drafts") == (e.status == "draft")) and (not q or q in k)]
rows = [{"key": k, "Outlet": entries[k].name, "Lean": LEAN_LABELS[entries[k].lean],
         "Approved": entries[k].status == "approved", "Country": entries[k].country,
         "Why": entries[k].reason, "Source": entries[k].source, "Updated": entries[k].updated} for k in keys]

if not rows:
    st.info("Nothing to show here." if entries else
            "No outlets yet. Open **Balanced news** and labels will be drafted for the outlets it shows.")
else:
    edited = st.data_editor(
        rows, hide_index=True, use_container_width=True, key=f"lean_editor_{only}_{q}",
        column_order=["Outlet", "Lean", "Approved", "Country", "Why", "Source", "Updated"],
        column_config={
            "Lean": st.column_config.SelectboxColumn(options=lean_names, required=True),
            "Approved": st.column_config.CheckboxColumn(help="Tick to approve the label as it is."),
            "Why": st.column_config.TextColumn(width="large"),
            "Outlet": st.column_config.TextColumn(disabled=True),
            "Source": st.column_config.TextColumn(disabled=True),
            "Updated": st.column_config.TextColumn(disabled=True),
        })
    changed = 0
    for old, new in zip(rows, edited):
        lean = by_name.get(new["Lean"], "unknown")
        if (lean, new["Approved"], new["Country"], new["Why"]) == \
                (by_name[old["Lean"]], old["Approved"], old["Country"], old["Why"]):
            continue
        e = entries[old["key"]]
        you = lean != e.lean or new["Why"] != e.reason
        # Editing the lean or reason is your judgement now; ticking Approved keeps the AI's source.
        table.set(e.name, lean, status="approved" if (new["Approved"] or you) else "draft",
                  reason=new["Why"], country=new["Country"], source="you" if you else e.source)
        changed += 1
    c1, c2, _ = st.columns([1, 1, 2])
    if c1.button(f"Save {changed} change(s)", type="primary", disabled=not changed):
        table.save()
        st.success("Saved.")
        st.rerun()
    if only == "Drafts" and c2.button(f"Approve all {len(rows)} shown",
                                      help="Accept every draft in this list as it is."):
        for r in rows:
            e = entries[r["key"]]
            table.set(e.name, e.lean, status="approved", reason=e.reason, country=e.country, source=e.source)
        table.save()
        st.rerun()

with st.expander("Add or change an outlet by name"):
    with st.form("add_outlet", clear_on_submit=True):
        a1, a2, a3 = st.columns([3, 2, 2])
        name = a1.text_input("Outlet name (as shown on the news pages)")
        lean = a2.selectbox("Lean", lean_names, index=2)
        country = a3.text_input("Country", value="India")
        why = st.text_input("Why (optional)")
        if st.form_submit_button("Save outlet"):
            if not name.strip():
                st.error("Enter the outlet's name.")
            else:
                table.set(name.strip(), by_name[lean], status="approved", reason=why, country=country)
                table.save()
                st.success(f"Saved {name.strip()} as {lean}.")

st.download_button("Download the table (JSON)", table.path.read_bytes() if table.path.exists() else b"{}",
                   file_name="outlet_leans.json", mime="application/json")
st.caption(f"Stored in `{table.path.name}` in the project's `data` folder. Keys ignore case: "
           f"“{outlet_key('The Hindu')}” matches “The Hindu”.")
