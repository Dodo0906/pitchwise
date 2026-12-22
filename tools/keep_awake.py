"""Open the website in a real browser, so Streamlit Community Cloud doesn't put it to sleep.

Streamlit puts apps to sleep after 12 hours without visitors. A plain web request doesn't count as a visitor, so
this opens the page in headless Chrome, presses the wake-up button if the app is asleep, and stays for a moment
once the app is really running. GitHub runs it every few hours (.github/workflows/keep-awake.yml). It exits with
an error if the app doesn't come up, and GitHub then emails the repository owner.

    python tools/keep_awake.py [address]
"""
import sys
import time

from selenium import webdriver
from selenium.common.exceptions import WebDriverException

URL = sys.argv[1] if len(sys.argv) > 1 else "https://pitchwise.streamlit.app/"
WAIT = 180     # seconds for the app to come up (waking takes about 30, a new version a few minutes)
STAY = 20      # seconds to stay connected afterwards
ATTEMPTS = 2

# Looks at the page and at the app inside it (Streamlit Cloud shows the app in a frame from the same address).
PROBE = """
const docs = [document];
for (const f of document.querySelectorAll('iframe')) {
  try { if (f.contentDocument && f.contentDocument.body) docs.push(f.contentDocument); } catch (e) {}
}
for (const d of docs) {
  const wake = [...d.querySelectorAll('button')].find(b => /back up/i.test(b.innerText));
  if (wake) { wake.click(); return 'asleep'; }
}
for (const d of docs) {
  const text = d.body ? d.body.innerText : '';
  if (d.querySelector('[data-testid="stException"]')) return 'error in the app';
  if (/^\\s*(.{0,3}\\s*)?Oh no\\b|Error running app|over its resource limits/im.test(text)) return 'app is down';
  if (d.querySelector('[data-testid="stApp"]') && text.includes('Pitchwise')) return 'running';
}
return 'loading';
"""


def visit() -> bool:
    opts = webdriver.ChromeOptions()
    opts.add_argument("--headless=new")
    opts.add_argument("--window-size=1280,900")
    driver = webdriver.Chrome(options=opts)
    try:
        driver.set_page_load_timeout(60)
        driver.get(URL)
        start, last = time.monotonic(), ""
        while time.monotonic() - start < WAIT:
            state = driver.execute_script(PROBE)
            if state != last:
                print(f"{time.monotonic() - start:5.0f} s  {state}", flush=True)
                last = state
            if state == "running":
                time.sleep(STAY)
                state = driver.execute_script(PROBE)
                print(f"{time.monotonic() - start:5.0f} s  still {state}", flush=True)
                return state == "running"
            time.sleep(5 if state == "asleep" else 2)
        return False
    finally:
        driver.quit()


for n in range(1, ATTEMPTS + 1):
    print(f"Visit {n} to {URL}", flush=True)
    try:
        if visit():
            print("The site is awake.")
            sys.exit(0)
    except WebDriverException as e:
        print(f"browser problem: {(e.msg or str(e)).splitlines()[0]}", flush=True)
print("The site didn't come up. Look at it, and at Manage app on share.streamlit.io.")
sys.exit(1)
