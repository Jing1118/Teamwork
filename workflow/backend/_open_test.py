import json, os, time, ai_web, llm

def feat(key, label, fields, actions):
    return {"key": key, "label": label, "entity": key,
            "desc": label + "的完整业务实现", "business_rules": [], "acceptance": [],
            "review_notes": [], "fields": fields, "actions": actions}

def f(n, l, t="text"):
    return {"name": n, "label": l, "type": t, "required": True}

def a(k, l, m, p):
    return {"key": k, "label": l, "method": m, "path": p, "desc": l}

# 一个与交付包里任何项目都不同的全新领域规格，用于验证开放式生成入口
spec = {
    "project": {"name": "社区图书借阅管理系统", "goal": "交付可运行的图书借阅管理后台",
                "users": ["读者", "管理员"], "scope_note": "目录/借阅/读者/逾期罚款"},
    "features": [
        feat("book_catalog", "图书目录", [f("title", "书名"), f("isbn", "ISBN"), f("stock", "馆藏数量", "number")],
             [a("add_book", "新增图书", "POST", "/api/book_catalog/add")]),
        feat("borrow_record", "借阅记录", [f("reader", "读者姓名"), f("book", "书名"), f("due_date", "应还日期")],
             [a("borrow", "借阅登记", "POST", "/api/borrow_record/borrow")]),
        feat("member_management", "读者管理", [f("name", "姓名"), f("phone", "联系电话")],
             [a("add_member", "新增读者", "POST", "/api/member_management/add")]),
        feat("overdue_fine", "逾期罚款", [f("reader", "读者姓名"), f("amount", "金额", "number")],
             [a("pay_fine", "缴纳罚款", "PUT", "/api/overdue_fine/pay")]),
    ],
    "mode": "generic", "source": "open_test",
    "stack": {"backend": "python-stdlib", "db": "sqlite3", "frontend": "vanilla-js", "deps": []},
}
h = ai_web._spec_hash(spec)
print("NEW SPEC hash=%s project=%s features=%s" % (
    h, spec["project"]["name"], [x["key"] for x in spec["features"]]), flush=True)
# 保留上一轮真实模型已通过闸门的分段（断点续传），验证开放式入口能自动补齐剩余段
ai_web.clear_verified_cache()
t = time.time()
out = ai_web.generate(spec, llm=llm.get_llm())
files = {"index.html": out["html"], "style.css": out["css"], "app.js": out["js"]}
errs = ai_web._browser_verify(files, spec)
print("RESULT elapsed=%.1fs attempts=%s model=%s html/css/js=%d/%d/%d browser=%s" % (
    time.time()-t, out.get("attempts"), out.get("model"),
    len(out["html"]), len(out["css"]), len(out["js"]),
    "PASS" if not errs else errs), flush=True)
print("SEGMENTS=%s" % (sorted(k for k in ai_web._load_segments(spec)
                              if not k.startswith("_"))), flush=True)
