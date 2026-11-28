import os
import re
import json
import time
import html
import requests

from dotenv import load_dotenv

load_dotenv()

# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

BUFFER_API_URL = "https://api.buffer.com"

BUFFER_API_KEY = os.getenv("BUFFER_API_KEY", "")
BUFFER_TWITTER_CHANNEL_ID = os.getenv("BUFFER_TWITTER_CHANNEL_ID", "")

WORDPRESS_API_URL = "https://americamornings.com/wp-json/wp/v2/get-posts"

# Maximum articles to process per run.
MAX_POSTS = 40

# Delay between publishing attempts.
DELAY_SECONDS = 10

# Maximum tweet length.
MAX_TWEET_LENGTH = 270

# X counts every link as 23 characters.
URL_LENGTH = 23

REQUEST_TIMEOUT = 60

# Remembers which articles were already posted, so reruns don't repost.
STATE_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "posted_twitter_buffer.json"
)

session = requests.Session()

# --------------------------------------------------
# BUFFER GRAPHQL MUTATION
# --------------------------------------------------

CREATE_POST_MUTATION = """
mutation CreatePost($input: CreatePostInput!) {
    createPost(input: $input) {
        ... on PostActionSuccess {
            post {
                id
                text
                dueAt
                assets {
                    id
                    mimeType
                }
            }
        }
        ... on MutationError {
            message
        }
    }
}
"""

# --------------------------------------------------
# HELPERS
# --------------------------------------------------

def clean_value(value):
    """Convert WordPress values into clean plain text."""

    if isinstance(value, dict):
        value = value.get("rendered", "")

    if not isinstance(value, str):
        return ""

    value = html.unescape(value)
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"\s+", " ", value)

    return value.strip()


def truncate(text, limit):
    """Cut text at a word boundary and add an ellipsis."""

    if len(text) <= limit:
        return text

    if limit <= 1:
        return ""

    cut = text[: limit - 1].rstrip()

    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]

    return cut.rstrip(" ,.;:-") + "…"


def build_tweet(title, content, permalink):
    """Build: title + short content + link (link counts as 23 characters)."""

    available = MAX_TWEET_LENGTH - URL_LENGTH - 2

    if len(title) >= available:
        title = truncate(title, available)
        return f"{title}\n\n{permalink}"

    content_room = available - len(title) - 2

    if content and content_room >= 20:
        content = truncate(content, content_room)
        return f"{title}\n\n{content}\n\n{permalink}"

    return f"{title}\n\n{permalink}"


def tweet_length(text, permalink):
    """Length as X counts it (link = 23 characters)."""

    return len(text) - len(permalink) + URL_LENGTH


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            return set(json.load(file))
    except (FileNotFoundError, ValueError):
        return set()


def save_state(posted):
    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(sorted(posted), file)


# --------------------------------------------------
# WORDPRESS API
# --------------------------------------------------

def fetch_wordpress_posts():
    """Fetch the latest articles from the WordPress REST API."""

    response = session.get(WORDPRESS_API_URL, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()

    try:
        articles = response.json()
    except ValueError as error:
        raise RuntimeError("WordPress returned invalid JSON.") from error

    if not isinstance(articles, list):
        raise ValueError("WordPress API did not return a JSON list.")

    articles = articles[:MAX_POSTS]
    print(f"WordPress articles available: {len(articles)}")

    return articles


# --------------------------------------------------
# BUFFER GRAPHQL REQUEST
# --------------------------------------------------

def buffer_request(query, variables):
    """Send a GraphQL request to Buffer."""

    headers = {
        "Authorization": f"Bearer {BUFFER_API_KEY}",
        "Content-Type": "application/json",
    }

    response = session.post(
        BUFFER_API_URL,
        headers=headers,
        json={"query": query, "variables": variables},
        timeout=REQUEST_TIMEOUT,
    )

    response.raise_for_status()

    try:
        result = response.json()
    except ValueError as error:
        raise RuntimeError(
            f"Buffer returned invalid JSON: {response.text[:500]}"
        ) from error

    if result.get("errors"):
        raise RuntimeError(f"Buffer GraphQL error: {result['errors']}")

    return result


# --------------------------------------------------
# PUBLISH TWITTER POST
# --------------------------------------------------

def publish_twitter_post(article):
    """Publish one WordPress article to X (Twitter) through Buffer."""

    article_id = article.get("id", "unknown")

    title = clean_value(article.get("title"))
    content = clean_value(
        article.get("excerpt")
        or article.get("description")
        or article.get("content")
    )
    permalink = clean_value(article.get("permalink"))
    image_url = clean_value(
        article.get("featured_image")
        or article.get("featured_image_url")
        or article.get("image")
    )

    if not title:
        raise ValueError("Article title is missing.")

    if not permalink:
        raise ValueError("Article permalink is missing.")

    post_text = build_tweet(title, content, permalink)
    length = tweet_length(post_text, permalink)

    print(f"Title: {title}")
    print(f"Post length: {length}/{MAX_TWEET_LENGTH} characters")

    if length > MAX_TWEET_LENGTH:
        raise ValueError("Post exceeds the character limit.")

    post_input = {
        "text": post_text,
        "channelId": BUFFER_TWITTER_CHANNEL_ID,
        "schedulingType": "automatic",
        "mode": "shareNow",
    }

    # Attach the WordPress featured image.
    if image_url:
        if image_url.startswith(("https://", "http://")):
            post_input["assets"] = [{"image": {"url": image_url}}]
        else:
            print("WARNING: Invalid featured image URL.")

    result = buffer_request(CREATE_POST_MUTATION, {"input": post_input})

    create_result = result.get("data", {}).get("createPost") or {}

    if create_result.get("message"):
        raise RuntimeError(create_result["message"])

    post = create_result.get("post")

    if not post or not post.get("id"):
        raise RuntimeError(f"Unexpected Buffer response: {result}")

    print("SUCCESS: Twitter post created.")
    print(f"WordPress article ID: {article_id}")
    print(f"Buffer post ID: {post['id']}")
    print(f"Article URL: {permalink}")
    print(f"Image URL: {image_url or 'No image'}")

    return post


# --------------------------------------------------
# MAIN
# --------------------------------------------------

def main():

    if not BUFFER_API_KEY:
        raise SystemExit("BUFFER_API_KEY is missing from .env")

    if not BUFFER_TWITTER_CHANNEL_ID:
        raise SystemExit("BUFFER_TWITTER_CHANNEL_ID is missing from .env")

    try:
        articles = fetch_wordpress_posts()
    except (requests.RequestException, ValueError, RuntimeError) as error:
        raise SystemExit(f"Could not fetch WordPress articles: {error}")

    if not articles:
        print("No WordPress articles found.")
        return

    posted = load_state()

    # Oldest first, so the newest article ends up at the top of the timeline.
    articles = list(reversed(articles))

    successful = 0
    skipped = 0
    failed = 0

    for index, article in enumerate(articles, start=1):

        article_key = str(article.get("id") or article.get("permalink"))

        print(f"\n[{index}/{len(articles)}] Publishing Twitter post...")

        if article_key in posted:
            skipped += 1
            print("SKIPPED: Already posted.")
            continue

        try:
            publish_twitter_post(article)
            posted.add(article_key)
            save_state(posted)
            successful += 1

        except (requests.RequestException, RuntimeError, ValueError) as error:
            failed += 1
            print(f"FAILED: {error}")

        if index < len(articles):
            time.sleep(DELAY_SECONDS)

    print("\n========== TWITTER SUMMARY ==========")
    print(f"Total fetched: {len(articles)}")
    print(f"Successful: {successful}")
    print(f"Skipped (already posted): {skipped}")
    print(f"Failed: {failed}")


if __name__ == "__main__":
    main()