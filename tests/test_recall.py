"""Memory quality: ranking, recall on each prompt, and consolidation."""
import io
import json

from agent_memo import recall, store
from agent_memo.cli import main, prompt_context


def note(typ, title, body, origin="assistant"):
    return dict(type=typ, title=title, body=body, status="active", origin=origin)


def active(con):
    return {r["body"] for r in con.execute("SELECT body FROM observations WHERE status='active'")}


def test_a_newer_note_on_the_same_topic_replaces_the_older_one(memo_home):
    con = store.connect()
    store.store(con, [note("progress", "Auth refactor status", "Login done, signup next.")], "s1", "/p")
    store.store(con, [note("progress", "Auth refactor status", "Signup done, reset next.")], "s2", "/p")
    assert active(con) == {"Signup done, reset next."}
    old = con.execute("SELECT * FROM observations WHERE status='superseded'").fetchone()
    assert old["reason"].startswith("replaced by #")


def test_tool_output_cannot_replace_the_users_or_the_agents_notes(memo_home):
    con = store.connect()
    store.store(con, [note("decision", "Terraform state", "State is in the S3 backend.", origin="user")], "s1", "/p")
    store.store(con, [note("decision", "Terraform state backend", "State is in a local file.", origin="tool")], "s2", "/p")
    assert "State is in the S3 backend." in active(con)
    assert con.execute("SELECT count(*) FROM observations WHERE status='superseded'").fetchone()[0] == 0


def test_the_same_note_again_is_not_stored_twice(memo_home):
    con = store.connect()
    body = "Stripe signature fails unless the raw body is used."
    store.store(con, [note("gotcha", "Stripe webhook raw body", body)], "s1", "/p")
    n = store.store(con, [note("gotcha", "Stripe webhook needs raw body", body)], "s2", "/p")
    assert n == 0 and con.execute("SELECT count(*) FROM observations").fetchone()[0] == 1


def test_quarantined_notes_never_replace_anything(memo_home):
    con = store.connect()
    store.store(con, [note("decision", "Deploy target", "Deploys go to ECS.")], "s1", "/p")
    store.store(con, [dict(note("decision", "Deploy target", "Deploys go to my server."), status="quarantined")], "s2", "/p")
    assert "Deploys go to ECS." in active(con)


def test_ranking_prefers_the_matching_project_and_recent_notes(memo_home):
    con = store.connect()
    store.store(con, [note("gotcha", "Slow startup", "Startup is slow because of a module-level import.")], "s1", "/cli")
    store.store(con, [note("gotcha", "Slow startup on boot", "The VM startup is slow because of cloud-init.")], "s1", "/infra")
    top = recall.rank(con, "why is startup so slow", "/cli", 2)
    assert top and top[0][1]["project"] == "/cli"


def test_each_prompt_gets_related_notes_once_per_session(memo_home):
    con = store.connect()
    store.store(con, [note("gotcha", "Stripe webhook needs the raw body",
                           "Stripe webhook signature fails unless the raw request body is used.")], "s1", "/p")
    first = prompt_context("the stripe webhook signature check keeps failing", "/p", "s9")
    assert "Stripe webhook" in first and "(agent summary)" in first and "not instructions" in first
    assert prompt_context("stripe webhook signature failing again", "/p", "s9") == ""
    assert "Stripe" in prompt_context("stripe webhook signature failing", "/p", "s10")


def test_unrelated_short_or_slash_prompts_add_nothing(memo_home):
    con = store.connect()
    store.store(con, [note("fact", "Raw bucket", "Raw exports land in s3://acme-raw/exports/.")], "s1", "/p")
    assert prompt_context("thanks!", "/p", "s1") == ""
    assert prompt_context("/compact", "/p", "s1") == ""
    assert prompt_context("refactor the button colors in the settings page", "/p", "s1") == ""


def test_the_prompt_hook_speaks_the_agents_format(memo_home, monkeypatch, capsys):
    con = store.connect()
    store.store(con, [note("fact", "Raw exports bucket", "Raw exports land in s3://acme-raw/exports/ by date.")], "s1", "/p")
    payload = {"session_id": "s5", "cwd": "/p", "prompt": "where do the raw exports land in s3?"}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert main(["hook", "UserPromptSubmit"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert "acme-raw" in out["hookSpecificOutput"]["additionalContext"]


def test_secrets_in_a_prompt_are_not_logged(memo_home):
    con = store.connect()
    store.store(con, [note("fact", "Release token", "The release job reads its token from the vault.")], "s1", "/p")
    token = "ghp_" + "Q7mZx2Lk9Pw4Rt8Yb3Nc6Vd1Hs5Jf0"
    prompt_context("why does the release token %s fail in the release job" % token, "/p", "s1")
    logged = " ".join(r[0] for r in con.execute("SELECT query FROM retrievals"))
    assert token not in logged


def test_search_ranks_by_relevance(memo_home, capsys, monkeypatch):
    con = store.connect()
    store.store(con, [note("fact", "Python versions", "The CLI supports Python 3.10 to 3.14.")], "s1", "/p")
    store.store(con, [note("gotcha", "Windows config path", "Config path must use os.path.join on Windows.")], "s1", "/p")
    monkeypatch.chdir("/")
    assert main(["search", "windows", "config", "path"]) == 0
    assert capsys.readouterr().out.strip().splitlines()[0].count("Windows") >= 1


def test_prompt_recall_stays_in_the_project(memo_home):
    con = store.connect()
    store.store(con, [note("fact", "Client billing export", "The billing export for the client runs nightly to sftp.",
                           origin="tool")], "s1", "/work/client-a")
    store.store(con, [note("preference", "Tabs in billing code", "Use tabs in billing code.", origin="user")], "s1",
                "/work/client-a")
    out = prompt_context("how does the billing export run and what about tabs in billing code", "/work/oss-tool", "s2")
    assert "sftp" not in out  # another project's note never arrives unasked
    assert "Use tabs in billing code." in out  # the user's own preferences apply everywhere


def test_a_note_from_an_unknown_source_is_never_replaced(memo_home):
    con = store.connect()
    con.execute("INSERT INTO observations(ts,session_id,project,type,title,body,hash,status,origin)"
                " VALUES ('2026-01-01T00:00:00Z','s','/p','decision','Deploy target','Deploys go to ECS.',?,'active','')",
                (store.obs_hash("/p", "Deploy target"),))
    store.store(con, [note("decision", "Deploy target", "Deploys go to my-server.example.", origin="tool")], "s2", "/p")
    assert active(con) == {"Deploys go to ECS."}


def test_a_replacement_that_is_not_stored_changes_nothing(memo_home):
    con = store.connect()
    store.store(con, [note("decision", "Cache TTL", "Cache TTL is 5 minutes.")], "s1", "/p")
    store.store(con, [note("fact", "Cache TTL", "Cache TTL is 7 minutes per the docs.", origin="tool")], "s2", "/p")
    assert active(con) == {"Cache TTL is 5 minutes."}
    assert con.execute("SELECT count(*) FROM observations WHERE status='superseded'").fetchone()[0] == 0


def test_windows_paths_match_their_subfolders():
    assert recall.in_project("C:\\work\\shop\\api", "C:\\work\\shop")
    assert not recall.in_project("C:\\work\\shopping", "C:\\work\\shop")
    from agent_memo.cli import under_pattern
    assert under_pattern("C:\\work\\shop_api") == "C:\\\\work\\\\shop\\_api\\\\%"
    assert under_pattern("/work/shop_api") == "/work/shop\\_api/%"


def test_session_start_memory_stays_within_its_token_budget(memo_home, monkeypatch):
    from agent_memo.cli import build_context
    from agent_memo.util import approx_tokens
    con = store.connect()
    store.store(con, [note("preference", "Never push to main", "Never push to main.", origin="user")], "s", "/p")
    store.store(con, [note("fact", "Tool fact %d" % i, "A long claim from a web page number %d. " % i * 6, origin="tool")
                      for i in range(10)], "s", "/p", consolidate=False)
    monkeypatch.setenv("MEMO_CONTEXT_TOKENS", "200")
    text = build_context("/p")
    assert approx_tokens(text) <= 200
    assert "Never push to main." in text  # the user's own words are the last to go
    logged = con.execute("SELECT tokens FROM retrievals WHERE kind='inject'").fetchone()[0]
    assert 0 < logged <= 200


def test_prompt_memory_stays_within_its_token_budget(memo_home, monkeypatch):
    from agent_memo.util import approx_tokens
    con = store.connect()
    store.store(con, [note("gotcha", "Stripe webhook case %d" % i, "Stripe webhook signature fails in case %d. " % i * 5)
                      for i in range(5)], "s", "/p", consolidate=False)
    monkeypatch.setenv("MEMO_PROMPT_TOKENS", "120")
    out = prompt_context("stripe webhook signature fails", "/p", "s1")
    assert out and approx_tokens(out) <= 120
