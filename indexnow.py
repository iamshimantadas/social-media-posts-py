import os
import sys

import requests
from dotenv import load_dotenv

load_dotenv()

# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

SITE_HOST = "americamornings.com"

# Your custom endpoint first (same one your Buffer script uses),
# then the standard WordPress endpoint as a fallback.
CUSTOM_API_URL = f"https://{SITE_HOST}/wp-json/wp/v2/get-posts"
STANDARD_API_URL = f"https://{SITE_HOST}/wp-json/wp/v2/posts"

# Put these in .env:
#   INDEXNOW_KEY=1234567890abcdef1234567890abcdef
# The key file must exist at https://americamornings.com/<key>.txt
# and contain only the key itself.
INDEXNOW_KEY = os.getenv("INDEXNOW_KEY", "")
INDEXNOW_ENDPOINT = "https://api.indexnow.org/indexnow"

MAX_POSTS = 50  # submit the latest 40-50 articles

session = requests.Session()
session.headers.update({"User-Agent": "indexnow-submitter/1.0"})


# --------------------------------------------------
# WORDPRESS
# --------------------------------------------------

def fetch_post_urls():
    """Return a list of article URLs from the WordPress REST API."""

    # 1) Custom endpoint: items have a "permalink" field.
    try:
        response = session.get(CUSTOM_API_URL, timeout=60)
        response.raise_for_status()
        data = response.json()

        if isinstance(data, list) and data:
            urls = [
                item.get("permalink") or item.get("link")
                for item in data
                if isinstance(item, dict)
            ]
            urls = [u for u in urls if u]
            if urls:
                print(f"Custom endpoint returned {len(urls)} URLs.")
                return urls[:MAX_POSTS]
    except (requests.RequestException, ValueError) as error:
        print(f"Custom endpoint failed ({error}), trying standard one...")

    # 2) Standard WordPress endpoint: items have a "link" field.
    response = session.get(
        STANDARD_API_URL,
        params={
            "per_page": MAX_POSTS,  # WordPress allows max 100
            "orderby": "date",
            "order": "desc",
            "_fields": "id,link",
        },
        timeout=60,
    )
    response.raise_for_status()
    data = response.json()

    urls = [item["link"] for item in data if item.get("link")]
    print(f"Standard endpoint returned {len(urls)} URLs.")
    return urls[:MAX_POSTS]


# --------------------------------------------------
# INDEXNOW
# --------------------------------------------------

def submit_bulk(urls):
    """Submit all URLs to IndexNow in a single POST request."""

    payload = {
        "host": SITE_HOST,
        "key": INDEXNOW_KEY,
        "keyLocation": f"https://{SITE_HOST}/{INDEXNOW_KEY}.txt",
        "urlList": urls,
    }

    response = session.post(
        INDEXNOW_ENDPOINT,
        json=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        timeout=60,
    )

    # 200 = OK, 202 = accepted (key validation pending)
    # 400 bad request, 403 key invalid, 422 URLs don't match host,
    # 429 too many requests
    print(f"IndexNow response: {response.status_code} {response.text[:200]}")
    return response.status_code in (200, 202)


def submit_single(url):
    """Single-URL GET version, like the example in your question."""

    response = session.get(
        INDEXNOW_ENDPOINT,
        params={"url": url, "key": INDEXNOW_KEY},
        timeout=30,
    )
    print(f"{response.status_code} - {url}")
    return response.status_code in (200, 202)


# --------------------------------------------------
# MAIN
# --------------------------------------------------

def main():
    if not INDEXNOW_KEY:
        raise SystemExit("Please set INDEXNOW_KEY in your .env file.")

    try:
        urls = fetch_post_urls()
    except (requests.RequestException, ValueError) as error:
        raise SystemExit(f"Could not fetch WordPress posts: {error}")

    if not urls:
        raise SystemExit("No post URLs found.")

    print(f"Submitting {len(urls)} URLs to IndexNow...")
    for u in urls:
        print(" -", u)

    # Pass "--one-by-one" to use the GET style instead of one bulk POST.
    if "--one-by-one" in sys.argv:
        ok = sum(submit_single(u) for u in urls)
        print(f"\nSubmitted {ok}/{len(urls)} URLs.")
    else:
        if submit_bulk(urls):
            print(f"\nSuccess: {len(urls)} URLs submitted.")
        else:
            print("\nSubmission failed. Check the key file and host.")


if __name__ == "__main__":
    main()