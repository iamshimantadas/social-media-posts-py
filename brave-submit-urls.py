"""
Submit the latest 40 americamornings.com post URLs to Brave Search
(https://search.brave.com/submit-url) using Selenium + ChromeDriver and your
EXISTING Chrome profile.

Setup (once):
    pip install requests selenium

    Selenium 4.6+ downloads the matching chromedriver automatically.
    To use your own chromedriver.exe, set CHROMEDRIVER_PATH below.

IMPORTANT: close ALL Chrome windows before running. Chrome cannot open the
same profile twice, so Selenium fails if Chrome is already using it.

Run:
    python brave_submit_selenium.py
    python brave_submit_selenium.py --profile "Profile 1"   # other Chrome profile
    python brave_submit_selenium.py --force                  # ignore submitted history
    python brave_submit_selenium.py --limit 10               # fewer URLs (testing)

Everything is logged to the console and to brave_submit.log.
"""

import argparse
import json
import logging
import random
import time
from datetime import date
from pathlib import Path

import requests
from selenium import webdriver
from selenium.common.exceptions import (
    SessionNotCreatedException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

# --------------------------------------------------
# CONFIG
# --------------------------------------------------

SITE_HOST = "americamornings.com"
CUSTOM_API_URL = f"https://{SITE_HOST}/wp-json/wp/v2/get-posts"
STANDARD_API_URL = f"https://{SITE_HOST}/wp-json/wp/v2/posts"
BRAVE_SUBMIT_PAGE = "https://search.brave.com/submit-url"

# Chrome 136+ blocks automation on the DEFAULT "User Data" folder, so use a
# dedicated folder. It is a real Chrome profile that is created on first run
# and kept afterwards (cookies, settings, any captcha you solve stay saved).
# Original default folder (does NOT work with Chrome 136+):
#   C:\Users\SHIMANTA DAS\AppData\Local\Google\Chrome\User Data
CHROME_USER_DATA_DIR = r"C:\Users\SHIMANTA DAS\ChromeAutomationProfile"
CHROME_PROFILE_DIR = "Default"  # profile folder inside the folder above
CHROMEDRIVER_PATH = None  # e.g. r"C:\tools\chromedriver.exe"; None = auto

POST_LIMIT = 40
DELAY_RANGE = (5, 10)  # seconds between submissions
PAGE_TIMEOUT = 30  # seconds to wait for the form
RESULT_TIMEOUT = 60  # seconds to wait for the success message

BASE_DIR = Path(__file__).resolve().parent
STATE_FILE = BASE_DIR / "brave_submitted.json"
LOG_FILE = BASE_DIR / "brave_submit.log"

# Locators taken from the Brave form HTML
URL_INPUT = (By.CSS_SELECTOR, "form input#url")
SUBMIT_BUTTON = (By.CSS_SELECTOR, "form button[name='captcha-button']")
SUCCESS_BOX = (
    By.XPATH,
    "//form//div[contains(@class,'info')]"
    "[contains(normalize-space(.),'Success')]",
)
INFO_BOX = (By.CSS_SELECTOR, "form div.info")

log = logging.getLogger("brave_submit")


def setup_logging():
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s", "%H:%M:%S")
    for handler in (
        logging.StreamHandler(),
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
    ):
        handler.setFormatter(fmt)
        log.addHandler(handler)


# --------------------------------------------------
# WORDPRESS
# --------------------------------------------------

def fetch_urls(limit):
    session = requests.Session()
    session.headers.update({"User-Agent": "brave-submit/2.0"})

    try:
        log.info("Fetching latest posts from custom endpoint...")
        r = session.get(CUSTOM_API_URL, timeout=60)
        r.raise_for_status()
        urls = [
            (i.get("permalink") or i.get("link"))
            for i in r.json()
            if isinstance(i, dict)
        ]
        urls = [u for u in urls if u]
        if urls:
            log.info("Custom endpoint returned %d URLs.", len(urls))
            return urls[:limit]
        log.warning("Custom endpoint returned no URLs, using standard API.")
    except (requests.RequestException, ValueError) as error:
        log.warning("Custom endpoint failed (%s), using standard API.", error)

    r = session.get(
        STANDARD_API_URL,
        params={
            "per_page": limit,
            "orderby": "date",
            "order": "desc",
            "_fields": "link",
        },
        timeout=60,
    )
    r.raise_for_status()
    urls = [i["link"] for i in r.json() if i.get("link")]
    log.info("Standard API returned %d URLs.", len(urls))
    return urls[:limit]


def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except ValueError:
            log.warning("State file is corrupt, starting fresh.")
    return {}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


# --------------------------------------------------
# BROWSER
# --------------------------------------------------

def make_driver(profile_dir):
    options = Options()
    options.add_argument(f"--user-data-dir={CHROME_USER_DATA_DIR}")
    options.add_argument(f"--profile-directory={profile_dir}")
    options.add_argument("--no-first-run")
    options.add_argument("--no-default-browser-check")
    options.add_argument("--start-maximized")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])

    service = Service(CHROMEDRIVER_PATH) if CHROMEDRIVER_PATH else Service()
    return webdriver.Chrome(service=service, options=options)


def page_snippet(driver, limit=300):
    try:
        text = driver.find_element(By.TAG_NAME, "body").text
        return " ".join(text.split())[:limit]
    except WebDriverException:
        return "<unreadable>"


def submit_one(driver, url):
    """Return (ok: bool, message: str)."""
    wait = WebDriverWait(driver, PAGE_TIMEOUT)

    driver.get(BRAVE_SUBMIT_PAGE)

    try:
        field = wait.until(EC.visibility_of_element_located(URL_INPUT))
    except TimeoutException:
        return False, f"Form not found. Page says: {page_snippet(driver)}"

    field.click()
    field.clear()
    field.send_keys(url)

    # The button starts disabled and is enabled once the URL is valid.
    try:
        button = wait.until(EC.element_to_be_clickable(SUBMIT_BUTTON))
    except TimeoutException:
        return False, "Submit button stayed disabled (URL rejected or captcha needed)."

    button.click()
    log.info("   clicked Submit, waiting for result...")

    try:
        box = WebDriverWait(driver, RESULT_TIMEOUT).until(
            EC.visibility_of_element_located(SUCCESS_BOX)
        )
        return True, " ".join(box.text.split())
    except TimeoutException:
        pass

    # No success message: report whatever the page shows.
    try:
        info = driver.find_element(*INFO_BOX).text
        info = " ".join(info.split())
    except WebDriverException:
        info = ""
    return False, f"No success message after {RESULT_TIMEOUT}s. {info or page_snippet(driver)}"


# --------------------------------------------------
# MAIN
# --------------------------------------------------

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", default=CHROME_PROFILE_DIR, help="Chrome profile folder name")
    parser.add_argument("--limit", type=int, default=POST_LIMIT, help="How many latest posts to fetch")
    parser.add_argument("--force", action="store_true", help="Ignore history, resubmit everything")
    args = parser.parse_args()

    setup_logging()
    log.info("=" * 60)
    log.info("Brave URL submit started (profile: %s)", args.profile)

    try:
        urls = fetch_urls(args.limit)
    except requests.RequestException as error:
        log.error("Could not fetch posts from WordPress: %s", error)
        return

    state = {} if args.force else load_state()
    full_state = load_state()
    new_urls = [u for u in urls if u not in state]
    log.info(
        "Fetched %d latest URLs, %d not submitted before.",
        len(urls), len(new_urls),
    )

    if not new_urls:
        log.info("Nothing to submit.")
        return

    try:
        driver = make_driver(args.profile)
    except SessionNotCreatedException as error:
        log.error(
            "Chrome could not start. Make sure CHROME_USER_DATA_DIR is NOT the "
            "default Chrome 'User Data' folder (Chrome 136+ blocks that) and that "
            "no chrome.exe is using the same folder.\n%s",
            str(error).splitlines()[0],
        )
        return
    except WebDriverException as error:
        log.error("Could not start Chrome: %s", str(error).splitlines()[0])
        return

    ok = failed = 0
    try:
        for n, url in enumerate(new_urls, start=1):
            log.info("[%d/%d] %s", n, len(new_urls), url)
            try:
                success, message = submit_one(driver, url)
            except WebDriverException as error:
                success, message = False, f"Browser error: {str(error).splitlines()[0]}"

            if success:
                ok += 1
                full_state[url] = date.today().isoformat()
                save_state(full_state)
                log.info("   SUCCESS: %s", message)
            else:
                failed += 1
                log.error("   FAILED: %s", message)

            if n < len(new_urls):
                delay = random.uniform(*DELAY_RANGE)
                log.info("   waiting %.1fs...", delay)
                time.sleep(delay)
    except KeyboardInterrupt:
        log.warning("Stopped by user.")
    finally:
        driver.quit()

    log.info("Done. Submitted: %d, failed: %d.", ok, failed)


if __name__ == "__main__":
    main()