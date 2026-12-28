#!/usr/bin/env python3
import json
import os
import datetime
import urllib.request
from pathlib import Path

USERNAME = os.environ["GH_USERNAME"]
TOKEN = os.environ["GH_TOKEN"]
API = "https://api.github.com"

HEADERS = {
    "Authorization": f"Bearer {TOKEN}",
    "Accept": "application/vnd.github+json",
    "User-Agent": f"{USERNAME}-profile-readme-bot",
}

def api_get(path):
    req = urllib.request.Request(API + path, headers=HEADERS)
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def get_profile_bio():
    """Fetch the bio from the authenticated user's profile."""
    user = api_get("/user")
    return (user.get("bio") or "").strip()

def replace_block(text, start_marker, end_marker, content):
    before, _, rest = text.partition(start_marker)
    _, _, after = rest.partition(end_marker)
    return f"{before}{start_marker}\n\n{content}\n\n{end_marker}{after}"

def repo_owner_from_url(repo_api_url):
    # https://api.github.com/repos/owner/name -> "owner"
    parts = repo_api_url.rstrip("/").split("/")
    return parts[-2]

def get_affiliated_repos():
    """Repos where you are owner, collaborator, or org member."""
    repos = []
    page = 1
    while True:
        batch = api_get(
            f"/user/repos?per_page=100&page={page}"
            "&affiliation=owner,collaborator,organization_member"
            "&sort=pushed&direction=desc"
        )
        if not batch:
            break
        repos.extend(batch)
        page += 1
    return repos

def get_pull_requests():
    """PRs authored by USERNAME, excluding any repo you're affiliated with."""
    prs = []
    page = 1
    while True:
        data = api_get(
            f"/search/issues?q=author:{USERNAME}+type:pr+is:public"
            f"&sort=updated&order=desc&per_page=100&page={page}"
        )
        items = data.get("items", [])
        if not items:
            break
        prs.extend(items)
        if len(items) < 100:
            break
        page += 1

    affiliated = {
        r["full_name"].lower()
        for r in get_affiliated_repos()
    }

    prs = [
        p for p in prs
        if repo_name_from_url(p["repository_url"]).lower() not in affiliated
    ]
    return prs

def repo_name_from_url(repo_api_url):
    # https://api.github.com/repos/owner/name -> "owner/name"
    return "/".join(repo_api_url.rstrip("/").split("/")[-2:])

def build_pr_section(prs):
    lines = []
    for pr in prs:
        full = repo_name_from_url(pr["repository_url"])
        repo_short = full.split("/")[-1]
        state = pr["state"]
        merged_at = (pr.get("pull_request") or {}).get("merged_at")

        if merged_at:
            status = "🟣 merged"
            date = merged_at[:10]
        elif state == "open":
            status = "🟢 open"
            date = pr["updated_at"][:10]
        else:
            status = "🔴 closed"
            date = pr["updated_at"][:10]

        lines.append(
            f"- **{date}** — {status} · [{pr['title']}]({pr['html_url']})  \n"
            f"  in [{full}](https://github.com/{full})"
        )
    return "\n".join(lines)

def get_repos():
    """Repos the user owns, plus repos where they authored a PR/issue."""
    # 1. Owned repos only (drop organization_member)
    owned = []
    page = 1
    while True:
        batch = api_get(
            f"/user/repos?per_page=100&page={page}"
            "&affiliation=owner"          # <-- was owner,collaborator,organization_member
            "&sort=pushed&direction=desc"
        )
        if not batch:
            break
        owned.extend(batch)
        page += 1

    # 2. Repos where you authored a PR (external contributions)
    pr_repos = {}
    page = 1
    while True:
        data = api_get(
            f"/search/issues?q=author:{USERNAME}+type:pr+is:public"
            f"&sort=updated&order=desc&per_page=100&page={page}"
        )
        items = data.get("items", [])
        if not items:
            break
        for item in items:
            full = repo_name_from_url(item["repository_url"])
            # track the latest PR date per repo
            d = (item.get("pull_request") or {}).get("merged_at") or item["updated_at"]
            if full not in pr_repos or d > pr_repos[full]:
                pr_repos[full] = d
        if len(items) < 100:
            break
        page += 1

    # 3. Merge: owned repos + PR'd repos, dedupe
    seen = {r["full_name"] for r in owned}
    repos = list(owned)

    for full, last_date in pr_repos.items():
        if full in seen:
            continue
        try:
            repo = api_get(f"/repos/{full}")
            repo["_my_last_date"] = last_date   # use YOUR contribution date
            repos.append(repo)
        except Exception:
            continue  # repo deleted / private

    return repos

def has_readme(full_name):
    """Return the HTML URL of the README if one exists, else None."""
    try:
        data = api_get(f"/repos/{full_name}/readme")
        return data.get("html_url")
    except Exception:
        return None

def get_last_contribution_date(repo):
    return repo.get("_my_last_date") or repo.get("pushed_at") or repo.get("updated_at") or ""

def load_custom_descriptions():
    p = Path("descriptions.json")
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))

def build_contributions_section(repos, custom):
    lines = []
    repos.sort(key=get_last_contribution_date, reverse=True)

    for repo in repos:
        name = repo["name"]
        full = repo["full_name"]
        desc = repo.get("description") or ""

        extra = custom.get(name, "").strip()
        if extra:
            desc = f"{desc} {extra}".strip() if desc else extra
        if not desc:
            desc = "_No description provided._"

        date = get_last_contribution_date(repo)[:10]
        readme_url = has_readme(full)

        title = f"[{name}]({repo['html_url']})"
        if readme_url:
            title += f" · [📖 README]({readme_url})"

        lines.append(f"- **{title}** - my last contribution: {date}  \n{desc}")

    return "\n".join(lines)

def get_gists():
    """Fetch all public gists owned by USERNAME."""
    gists = []
    page = 1
    while True:
        batch = api_get(f"/users/{USERNAME}/gists?per_page=100&page={page}")
        if not batch:
            break
        gists.extend(batch)
        page += 1
    return gists

def build_gist_section(gists, custom):
    lines = []
    for g in gists:
        files = list(g.get("files", {}).keys())
        desc = (g.get("description") or "").strip()

        extra = custom.get(g["id"], "").strip()
        if extra:
            desc = f"{desc} {extra}".strip() if desc else extra
        if not desc:
            desc = "_No description._"

        date = (g.get("updated_at") or g.get("created_at") or "")[:10]
        file_list = ", ".join(f"`{f}`" for f in files[:3])
        if len(files) > 3:
            file_list += f" (+{len(files) - 3} more)"

        lines.append(
            f"- **{date}** — [{desc}]({g['html_url']})  \n"
            f"  Files: {file_list}"
        )
    return "\n".join(lines)

def main():
    template = Path("README.template.md").read_text(encoding="utf-8")
    custom = load_custom_descriptions()

    # Bio
    bio = get_profile_bio()
    bio_block = bio if bio else "_No bio set on GitHub profile._"
    output = replace_block(template, "<!-- BIO_START -->", "<!-- BIO_END -->", bio_block)

    # PRs
    prs = get_pull_requests()
    prs_block = build_pr_section(prs) if prs else "_No public pull requests yet._"
    output = replace_block(output, "<!-- PRS_START -->", "<!-- PRS_END -->", prs_block)

    # Repo contributions
    repos = get_repos()
    repos = [r for r in repos if r["name"] != USERNAME]
    section = build_contributions_section(repos, custom)
    output = replace_block(output, "<!-- CONTRIBUTIONS_START -->", "<!-- CONTRIBUTIONS_END -->", section)

    # Gists (at the end)
    gists = get_gists()
    gists_block = build_gist_section(gists, custom) if gists else "_No public gists yet._"
    output = replace_block(output, "<!-- GISTS_START -->", "<!-- GISTS_END -->", gists_block)

    # Username replacement 
    output = output.replace("{{USERNAME}}", USERNAME)

    # Timestamp
    updated_at = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
    output = output.replace("{{UPDATED_AT}}", updated_at)

    Path("README.md").write_text(output, encoding="utf-8")
    print(f"README.md regenerated: bio={'yes' if bio else 'no'}, prs={len(prs)}, repos={len(repos)}, gists={len(gists)}")

if __name__ == "__main__":
    main()