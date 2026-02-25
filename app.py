from flask import Flask, render_template, request, redirect, url_for
from supabase import create_client, Client
from dotenv import load_dotenv
from datetime import date
import os

load_dotenv()

app = Flask(__name__)
supabase: Client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_ANON_KEY"])

# ── Helpers ───────────────────────────────────────────────────────────────────

def fmt_rupiah(amount):
    if amount is None: return "Rp 0"
    return "Rp {:,.0f}".format(amount).replace(",", ".")

def int_fmt(value):
    try: return "{:,.0f}".format(float(value)).replace(",", ".")
    except: return str(value)

def current_month():
    return date.today().strftime("%Y-%m")

def get_wallets():
    return supabase.table("wallets").select("*").order("created_at").execute().data or []

app.jinja_env.globals.update(fmt_rupiah=fmt_rupiah, current_month=current_month)
app.jinja_env.filters["int_fmt"] = int_fmt

CATEGORIES = ["Makan & Minum","Transport","Kesehatan","Entertainment","Belanja","Utilitas","Pendidikan","Investasi","Lainnya"]
WALLET_TYPES = ["emergency","buffer","long_term","living","fun"]
WALLET_TYPE_LABELS = {"emergency":"Darurat","buffer":"Buffer","long_term":"Jangka Panjang","living":"Hidup","fun":"Fun"}
WALLET_TYPE_COLORS = {"emergency":"#ef4444","buffer":"#f59e0b","long_term":"#6366f1","living":"#10b981","fun":"#ec4899"}
SOURCES = ["salary","freelance","bonus","passive","other"]
SOURCE_LABELS = {"salary":"Gaji","freelance":"Freelance","bonus":"Bonus","passive":"Pasif","other":"Lainnya"}

# ── Dashboard ──────────────────────────────────────────────────────────────────

@app.route("/")
def dashboard():
    wallets = get_wallets()
    month = current_month()

    expenses = supabase.table("expenses").select("category,amount").gte("date", f"{month}-01").execute().data or []
    income_all = supabase.table("income").select("date,amount").execute().data or []
    expense_all = supabase.table("expenses").select("date,amount").execute().data or []
    allocations = supabase.table("allocations").select("recommended_amount,actual_amount").execute().data or []
    budget = supabase.table("monthly_budget").select("*").eq("month", month).execute().data or []

    net_asset = sum(w["current_balance"] for w in wallets)

    category_map = {}
    for e in expenses:
        category_map[e["category"]] = category_map.get(e["category"], 0) + e["amount"]
    pie_data = [{"name": k, "value": v} for k, v in category_map.items()]

    month_map = {}
    for i in income_all:
        m = i["date"][:7]
        month_map.setdefault(m, {"income": 0, "expense": 0})["income"] += i["amount"]
    for e in expense_all:
        m = e["date"][:7]
        month_map.setdefault(m, {"income": 0, "expense": 0})["expense"] += e["amount"]
    line_data = [{"month": m, **v} for m, v in sorted(month_map.items())[-6:]]

    total_rec = sum(a["recommended_amount"] for a in allocations)
    total_act = sum(a["actual_amount"] for a in allocations)
    discipline = round((total_act / total_rec) * 100) if total_rec > 0 else 0

    underfunded = [w for w in wallets if w["target_amount"] > 0 and w["current_balance"] / w["target_amount"] < 0.5]
    over_budget = [
        {"category": b["category"], "spent": category_map.get(b["category"], 0), "target": b["target_amount"]}
        for b in budget if category_map.get(b["category"], 0) > b["target_amount"]
    ]
    this_income = sum(i["amount"] for i in income_all if i["date"][:7] == month)
    surplus = this_income - sum(e["amount"] for e in expenses)

    return render_template("dashboard.html",
        wallets=wallets, net_asset=net_asset, pie_data=pie_data,
        line_data=line_data, discipline=discipline,
        underfunded=underfunded, over_budget=over_budget, surplus=surplus,
        wallet_type_labels=WALLET_TYPE_LABELS, wallet_type_colors=WALLET_TYPE_COLORS
    )

# ── Income ─────────────────────────────────────────────────────────────────────

@app.route("/income")
def income_list():
    incomes = supabase.table("income").select("*").order("date", desc=True).limit(50).execute().data or []
    return render_template("income_list.html", incomes=incomes, source_labels=SOURCE_LABELS)

@app.route("/income/new", methods=["GET", "POST"])
def income_new():
    wallets = get_wallets()
    rules = supabase.table("income_rules").select("*,wallets(name)").execute().data or []

    if request.method == "POST":
        step = request.form.get("step", "1")

        if step == "1":
            date_val = request.form.get("date")
            source = request.form.get("source")
            amount = float(request.form.get("amount", "0").replace(".", "").replace(",", ""))
            notes = request.form.get("notes", "")
            matching = [r for r in rules if r["source"] == source]
            allocs = []
            if matching:
                for r in matching:
                    w = next((x for x in wallets if x["id"] == r["wallet_id"]), None)
                    rec = round((r["percentage"] / 100) * amount)
                    allocs.append({"wallet_id": r["wallet_id"], "wallet_name": w["name"] if w else "?",
                                   "recommended": rec, "actual": rec, "percentage": r["percentage"]})
            else:
                allocs.append({"wallet_id": wallets[0]["id"] if wallets else "",
                                "wallet_name": wallets[0]["name"] if wallets else "?",
                                "recommended": amount, "actual": amount, "percentage": 100})
            return render_template("income_preview.html",
                date=date_val, source=source, source_label=SOURCE_LABELS.get(source, source),
                amount=amount, notes=notes, allocations=allocs, fmt_rupiah=fmt_rupiah)

        elif step == "2":
            date_val = request.form.get("date")
            source = request.form.get("source")
            amount = float(request.form.get("amount"))
            notes = request.form.get("notes", "")
            wallet_ids = request.form.getlist("wallet_id")
            recommended = request.form.getlist("recommended")
            actual_vals = request.form.getlist("actual")

            inc = supabase.table("income").insert({
                "date": date_val, "source": source, "amount": amount, "notes": notes or None
            }).execute().data[0]

            for i, wid in enumerate(wallet_ids):
                rec = float(recommended[i])
                act = float(actual_vals[i].replace(".", "").replace(",", ""))
                supabase.table("allocations").insert({
                    "income_id": inc["id"], "wallet_id": wid,
                    "recommended_amount": rec, "actual_amount": act
                }).execute()
                if act > 0:
                    w = supabase.table("wallets").select("current_balance").eq("id", wid).single().execute().data
                    supabase.table("wallets").update({"current_balance": w["current_balance"] + act}).eq("id", wid).execute()
            return redirect(url_for("income_list"))

    return render_template("income_new.html", wallets=wallets, sources=SOURCES,
                           source_labels=SOURCE_LABELS, today=date.today().isoformat())

# ── Expenses ───────────────────────────────────────────────────────────────────

@app.route("/expenses")
def expenses_list():
    expenses = supabase.table("expenses").select("*,wallets(name)").order("date", desc=True).limit(50).execute().data or []
    return render_template("expenses_list.html", expenses=expenses)

@app.route("/expenses/new", methods=["GET", "POST"])
def expenses_new():
    wallets = get_wallets()
    if request.method == "POST":
        wallet_id = request.form.get("wallet_id")
        amount = float(request.form.get("amount", "0").replace(".", "").replace(",", ""))
        supabase.table("expenses").insert({
            "date": request.form.get("date"), "category": request.form.get("category"),
            "description": request.form.get("description") or None,
            "amount": amount, "wallet_id": wallet_id
        }).execute()
        w = supabase.table("wallets").select("current_balance").eq("id", wallet_id).single().execute().data
        supabase.table("wallets").update({"current_balance": max(0, w["current_balance"] - amount)}).eq("id", wallet_id).execute()
        return redirect(url_for("expenses_list"))
    return render_template("expenses_new.html", wallets=wallets, categories=CATEGORIES, today=date.today().isoformat())

# ── Budget ─────────────────────────────────────────────────────────────────────

@app.route("/budget", methods=["GET", "POST"])
def budget():
    month = current_month()
    if request.method == "POST":
        amount = float(request.form.get("amount", "0").replace(".", "").replace(",", ""))
        supabase.table("monthly_budget").upsert(
            {"month": month, "category": request.form.get("category"), "target_amount": amount},
            on_conflict="month,category"
        ).execute()
        return redirect(url_for("budget"))

    budget_data = supabase.table("monthly_budget").select("*").eq("month", month).execute().data or []
    expenses = supabase.table("expenses").select("category,amount").gte("date", f"{month}-01").execute().data or []
    spend_map = {}
    for e in expenses:
        spend_map[e["category"]] = spend_map.get(e["category"], 0) + e["amount"]

    rows = []
    for cat in CATEGORIES:
        b = next((b for b in budget_data if b["category"] == cat), None)
        target = b["target_amount"] if b else 0
        spent = spend_map.get(cat, 0)
        pct = round((spent / target) * 100) if target > 0 else 0
        rows.append({"category": cat, "target": target, "spent": spent, "pct": pct, "over": target > 0 and spent > target})
    return render_template("budget.html", rows=rows, categories=CATEGORIES, month=month)

# ── Wallets ────────────────────────────────────────────────────────────────────

@app.route("/wallets", methods=["GET", "POST"])
def wallets():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        target = float(request.form.get("target", "0").replace(".", "").replace(",", ""))
        if name:
            supabase.table("wallets").insert({
                "name": name, "type": request.form.get("type", "living"),
                "target_amount": target, "current_balance": 0
            }).execute()
        return redirect(url_for("wallets"))

    wallets_data = get_wallets()
    for w in wallets_data:
        w["pct"] = round((w["current_balance"] / w["target_amount"]) * 100) if w["target_amount"] > 0 else 0
        w["type_label"] = WALLET_TYPE_LABELS.get(w["type"], w["type"])
        w["type_color"] = WALLET_TYPE_COLORS.get(w["type"], "#888")
    return render_template("wallets.html", wallets=wallets_data, wallet_types=WALLET_TYPES, wallet_type_labels=WALLET_TYPE_LABELS)

# ── Rules ──────────────────────────────────────────────────────────────────────

@app.route("/rules", methods=["GET", "POST"])
def rules():
    wallets_data = get_wallets()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add":
            source = request.form.get("source")
            pct = float(request.form.get("percentage", 0))
            existing = supabase.table("income_rules").select("percentage").eq("source", source).execute().data or []
            if sum(r["percentage"] for r in existing) + pct <= 100:
                supabase.table("income_rules").insert({
                    "source": source, "wallet_id": request.form.get("wallet_id"), "percentage": pct
                }).execute()
        elif action == "delete":
            supabase.table("income_rules").delete().eq("id", request.form.get("rule_id")).execute()
        return redirect(url_for("rules"))

    rules_data = supabase.table("income_rules").select("*,wallets(name)").execute().data or []
    grouped = {}
    for s in SOURCES:
        grouped[s] = [r for r in rules_data if r["source"] == s]
        grouped[s + "_total"] = sum(r["percentage"] for r in grouped[s])
    return render_template("rules.html", grouped=grouped, wallets=wallets_data,
                           sources=SOURCES, source_labels=SOURCE_LABELS)

if __name__ == "__main__":
    app.run(debug=True)
