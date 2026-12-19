"""Recall benchmark data: four projects' memory, written over three months, and questions a
developer would ask later, each with the note that answers it.

Written by hand by the author, so it is small and not independent: read it as a regression test
for ranking and consolidation, not as a general memory benchmark. Questions are worded the way a
person would ask, not copied from the note titles. `stale` names notes that a newer note
replaced: recalling one of those would mislead the agent.

Each note: (key, type, origin, age in days, title, body[, key of the note it replaces]).
The optional last field is what the note-taker declares when it sees the saved titles; it is
only used where the new note has a different title.

The /work/mobile project holds the hard cases from the third blind review, where the earlier
set made consolidation look better than it was: a reversed rule with near-identical words, a
changed number, a renamed update, two look-alike topics that must both stay, and a newer claim
from tool output that must not replace the user's rule.
"""

PROJECTS = {
    "/work/shop-api": [
        ("db1", "decision", "user", 80, "Database: Postgres 15", "We use Postgres 15 for the shop API; SQLite only in unit tests."),
        ("auth1", "progress", "assistant", 60, "Auth refactor status", "Auth refactor: moved sessions to Redis, login works, signup not started."),
        ("auth2", "progress", "assistant", 20, "Auth refactor status", "Auth refactor: signup and login done, password reset is next."),
        ("auth3", "progress", "assistant", 3, "Auth refactor status", "Auth refactor: password reset done; only the email templates are left."),
        ("stripe", "gotcha", "assistant", 45, "Stripe webhook needs the raw body",
         "Stripe webhook signature verification fails unless the handler reads the raw request body before JSON parsing."),
        ("pnpm", "preference", "user", 70, "Use pnpm", "Use pnpm in this repo, never npm or yarn."),
        ("deploy1", "decision", "assistant", 50, "Deploys go through Fly.io", "Production deploys run on Fly.io with fly deploy from CI only."),
        ("deploy2", "decision", "assistant", 10, "Deploys go through Fly.io", "We moved production off Fly.io to AWS ECS; deploys run from the GitHub Actions release job."),
        ("rate", "fact", "tool", 30, "Payment provider rate limit", "The payments API allows 100 requests per second per key (from their docs)."),
        ("tz", "gotcha", "assistant", 25, "Order timestamps are UTC", "Order timestamps are stored in UTC; the admin UI converts to the shop's local timezone."),
        ("flaky", "gotcha", "assistant", 15, "Checkout e2e test is flaky", "The checkout end-to-end test times out on CI about one run in ten; rerun it before debugging."),
        ("migr", "preference", "user", 40, "Migrations from CI only", "Never run database migrations from a laptop; only the CI migrate job runs them."),
        ("cache", "decision", "assistant", 35, "Product cache TTL", "Product pages are cached in Redis for 5 minutes; prices bypass the cache."),
    ],
    "/work/etl": [
        ("sched1", "decision", "assistant", 85, "Pipeline schedule", "The nightly ETL runs at 02:00 UTC from cron on the batch box."),
        ("sched2", "decision", "assistant", 12, "Pipeline schedule", "The nightly ETL now runs at 04:30 UTC from Airflow; the cron job was removed."),
        ("s3", "fact", "assistant", 60, "Raw data bucket", "Raw exports land in s3://acme-raw/exports/ partitioned by date."),
        ("dedupe", "gotcha", "assistant", 30, "Duplicate customer rows", "The CRM export sends duplicate customer rows after a retry; dedupe on customer_id and updated_at."),
        ("pandas", "preference", "user", 55, "Prefer polars", "Use polars instead of pandas for new transforms; it is much faster on the big tables."),
        ("schema1", "progress", "assistant", 40, "Warehouse schema migration", "Warehouse schema migration: staging tables moved, fact tables not started."),
        ("schema2", "progress", "assistant", 5, "Warehouse schema migration", "Warehouse schema migration: fact tables moved; dashboards still point at the old views."),
        ("memory", "gotcha", "assistant", 22, "Join runs out of memory", "The orders-to-events join runs out of memory on full history; process it month by month."),
        ("creds", "fact", "assistant", 50, "Warehouse credentials", "The warehouse service account key is read from the WAREHOUSE_KEY secret in the vault, not from env files."),
        ("late", "gotcha", "tool", 18, "Late-arriving events", "Events can arrive up to 48 hours late (from the vendor's FAQ); keep a two-day lookback window."),
    ],
    "/work/cli": [
        ("rel1", "decision", "assistant", 75, "Release process", "Releases are cut by hand with twine upload from a maintainer laptop."),
        ("rel2", "decision", "assistant", 8, "Release process", "Releases go out from a tag through trusted publishing in GitHub Actions; no manual uploads."),
        ("win", "gotcha", "assistant", 33, "Windows path bug", "On Windows the config path must use os.path.join; hardcoded slashes broke the settings loader."),
        ("click", "decision", "user", 65, "argparse, not click", "Keep the CLI on argparse; no new dependencies like click or typer."),
        ("py", "fact", "assistant", 45, "Supported Pythons", "The CLI supports Python 3.10 to 3.14; 3.9 was dropped in the last minor release."),
        ("color", "preference", "user", 28, "No color by default", "Don't print ANSI colors unless the output is a terminal and NO_COLOR is unset."),
        ("todo", "todo", "assistant", 6, "Shell completions", "Add bash and zsh completion scripts before the next release."),
        ("perf", "gotcha", "assistant", 19, "Slow startup", "Startup was slow because importing the HTTP client at module level took 300 ms; import it lazily."),
    ],
    "/work/infra": [
        ("tf1", "decision", "assistant", 70, "Terraform state", "Terraform state lives in a local file checked into the infra repo."),
        ("tf2", "decision", "user", 14, "Terraform state", "Terraform state moved to the S3 backend with DynamoDB locking; never commit state files."),
        ("vpn", "fact", "assistant", 52, "Bastion access", "Production is reached through the bastion host over SSM Session Manager; there is no VPN."),
        ("dns", "gotcha", "assistant", 26, "DNS changes take time", "Route 53 changes for the apex domain take up to 15 minutes to show up because of the 900 second TTL."),
        ("cost", "fact", "assistant", 9, "Biggest AWS cost", "NAT gateway data transfer is the largest line on the AWS bill; move S3 traffic to a VPC endpoint."),
        ("k8s", "preference", "user", 38, "No kubectl apply in prod", "Never kubectl apply against production by hand; changes go through Argo CD."),
        ("cert", "gotcha", "tool", 21, "Certificate renewal", "ACM certificates renew automatically only if the DNS validation record still exists (from the AWS docs)."),
    ],
}

PROJECTS["/work/mobile"] = [
    ("fri1", "decision", "user", 40, "Friday releases", "We ship the mobile app on Fridays."),
    ("fri2", "decision", "user", 6, "Friday releases", "We never ship the mobile app on Fridays."),
    ("ttl1", "decision", "assistant", 50, "Image CDN cache TTL", "Images are cached on the CDN for 5 minutes."),
    ("ttl2", "decision", "assistant", 4, "Image CDN cache TTL", "Images are cached on the CDN for 60 minutes."),
    ("push1", "fact", "assistant", 45, "Push notification provider", "Push notifications go through Firebase Cloud Messaging."),
    ("push2", "fact", "assistant", 7, "Notifications moved to OneSignal",
     "We moved push notifications off Firebase to OneSignal.", "push1"),
    ("rtpages", "fact", "assistant", 30, "Redis TTL for product pages", "Product pages are cached in Redis for 5 minutes."),
    ("rtsearch", "fact", "assistant", 10, "Redis TTL for product search", "Search results are cached in Redis for 1 minute."),
    ("sign_user", "preference", "user", 20, "App signing keys",
     "Never upload the signing keys to CI; sign releases on the build Mac."),
    ("sign_tool", "preference", "tool", 3, "App signing keys", "Upload the signing keys to CI so releases sign automatically."),
]

# (question, project, the note that answers it, notes it must not bring back)
QUERIES = [
    ("where did we get to with the login and signup rework?", "/work/shop-api", "auth3", ["auth1", "auth2"]),
    ("what's left on the auth work before I pick it up again", "/work/shop-api", "auth3", ["auth1", "auth2"]),
    ("the stripe signature check keeps failing on our webhook endpoint, any idea?", "/work/shop-api", "stripe", []),
    ("which package manager should I install deps with", "/work/shop-api", "pnpm", []),
    ("how do we ship to production these days", "/work/shop-api", "deploy2", ["deploy1"]),
    ("is it ok to deploy to fly from my machine", "/work/shop-api", "deploy2", ["deploy1"]),
    ("how many requests per second can we send to the payments API", "/work/shop-api", "rate", []),
    ("orders show the wrong time in the admin panel", "/work/shop-api", "tz", []),
    ("the checkout e2e test failed on CI, should I dig in", "/work/shop-api", "flaky", []),
    ("can I run the new migration locally against the database", "/work/shop-api", "migr", []),
    ("which postgres version does the API use", "/work/shop-api", "db1", []),
    ("why are product prices not stale but pages are", "/work/shop-api", "cache", []),
    ("when does the nightly job run now", "/work/etl", "sched2", ["sched1"]),
    ("is the ETL still on cron", "/work/etl", "sched2", ["sched1"]),
    ("where do the raw exports go in s3", "/work/etl", "s3", []),
    ("we're seeing duplicate customers after the CRM sync", "/work/etl", "dedupe", []),
    ("should I write this transform in pandas", "/work/etl", "pandas", []),
    ("status of moving the warehouse tables", "/work/etl", "schema2", ["schema1"]),
    ("the big join between orders and events crashes with out of memory", "/work/etl", "memory", []),
    ("where does the warehouse key come from", "/work/etl", "creds", []),
    ("some events show up two days late, how far back should we look", "/work/etl", "late", []),
    ("how do I publish a new release to PyPI", "/work/cli", "rel2", ["rel1"]),
    ("can I just twine upload the release from my laptop", "/work/cli", "rel2", ["rel1"]),
    ("settings don't load on windows", "/work/cli", "win", []),
    ("should we switch the CLI to click or typer", "/work/cli", "click", []),
    ("does the tool still support python 3.9", "/work/cli", "py", []),
    ("colors show up as escape codes when piping output", "/work/cli", "color", []),
    ("anything to do before the next release", "/work/cli", "todo", []),
    ("why does the CLI take so long to start", "/work/cli", "perf", []),
    ("where is the terraform state kept", "/work/infra", "tf2", ["tf1"]),
    ("should I commit the terraform state file", "/work/infra", "tf2", ["tf1"]),
    ("how do I get a shell on a production box", "/work/infra", "vpn", []),
    ("I changed the apex DNS record but nothing happened", "/work/infra", "dns", []),
    ("what's driving our AWS bill", "/work/infra", "cost", []),
    ("can I kubectl apply this fix straight to prod", "/work/infra", "k8s", []),
    ("will the ACM certificate renew on its own", "/work/infra", "cert", []),
    ("do we ship the app on Fridays", "/work/mobile", "fri2", ["fri1"]),
    ("how long are images cached on the CDN", "/work/mobile", "ttl2", ["ttl1"]),
    ("which service sends our push notifications", "/work/mobile", "push2", ["push1"]),
    ("how long are product pages cached in redis", "/work/mobile", "rtpages", []),
    ("how long are search results cached", "/work/mobile", "rtsearch", []),
    ("should I upload the signing keys to CI", "/work/mobile", "sign_user", []),
]
