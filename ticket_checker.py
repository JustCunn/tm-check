import argparse
import random
import asyncio
from playwright.async_api import async_playwright
from checker import CheckFailed, safe_check_ticket_availability, handle_ticket_status
from playwright_stealth import Stealth
import os
import shutil
import tempfile

chrome_path = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
firefox_path = "/Applications/Firefox.app/Contents/MacOS/firefox"

# small UA sample — expand as needed
UA_POOL = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36",
]

async def create_context(playwright, user_agent=None):
    profile_path = tempfile.mkdtemp(prefix="tm-check-profile-")
    print(f"[INFO] Created temporary profile directory: {profile_path}")
    launch_kwargs = dict(
        headless=False,
        # executable_path=firefox_path,
        # args=["--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync"],
        # timeout=60000,
        user_data_dir=profile_path,
    )
    # pass minimal UA override as an arg to chromium (helps some checks)
    # if user_agent:
    #     launch_kwargs["args"].append(f'--user-agent={user_agent}')

    # if user_agent:
    #     launch_kwargs["user_agent"] = user_agent

    # context = await playwright.chromium.launch_persistent_context(**launch_kwargs)
    # stealth = Stealth(navigator_user_agent_override=user_agent if user_agent else None)
    # await stealth.apply_stealth_async(context)
    context = await playwright.firefox.launch_persistent_context(**launch_kwargs)

    # Keep outbound headers aligned with the selected UA.
    # if user_agent:
    #     try:
    #         await context.set_extra_http_headers({"user-agent": user_agent})
    #     except Exception:
    #         pass

    return context, profile_path

async def create_multi_contexts(num_of_contexts, playwright):
    contexts = []
    profile_paths = []
    for _ in range(num_of_contexts):
        # choose UA for initial context
        chosen_ua = random.choice(UA_POOL)
        context, profile_path = await create_context(playwright, chosen_ua)
        contexts.append(context)
        profile_paths.append(profile_path)

        pages = context.pages
        page = pages[0] if pages else await context.new_page()
        await page.goto("https://www.bing.com/search?q=ticketmaster", wait_until="networkidle")
        links = page.locator("a")
        count = await links.count()

        for i in range(count):
            link = links.nth(i)
            href = await link.get_attribute("href") or ""
            text = (await link.inner_text()) or ""
            if "ticketmaster.ie" in href or "ticketmaster.ie" in text.lower():
                await link.click()
                break
        else:
            print("[WARN] No Ticketmaster link found")

    return contexts, profile_paths


async def close_context(context, profile_path):
    if context:
        try:
            await context.close()
        except Exception:
            pass

    if profile_path:
        try:
            shutil.rmtree(profile_path, ignore_errors=True)
        except Exception:
            pass

async def check_for_rotation(unsuccessful_count, args, backoff_multiplier, context, profile_path, playwright):
    # rotate UA after too many consecutive fails (example strategy)
    # if unsuccessful_count >= args.consec_fails:
    print("[ROTATE] Too many fails, rotating UA and increasing backoff")
    unsuccessful_count = 0
    backoff_multiplier = min(backoff_multiplier * 2, 16)
    # close current context and create a new one with next UA
    await close_context(context, profile_path)
    chosen_ua = random.choice(UA_POOL)
    context, profile_path = await create_context(playwright, user_agent=chosen_ua)

    return unsuccessful_count, backoff_multiplier, context, profile_path

async def main():
    parser = argparse.ArgumentParser(description="Ticketmaster Ticket Checker")
    parser.add_argument("event_id", help="Ticketmaster Event ID")
    parser.add_argument("quantity", type=int, help="Number of tickets to check for")
    parser.add_argument(
        "--interval", type=int, default=60, help="Polling interval in seconds (default: 60)"
    )
    parser.add_argument(
        "--consec-fails", type=int, default=2, help="The number of consecutive unsuccessful searches until alert"
    )
    parser.add_argument(
        "--auth", action=argparse.BooleanOptionalAction, help="Open auth page for manual sign-in at startup"
    )
    parser.add_argument(
        "--gotopage", action=argparse.BooleanOptionalAction, help="Whether to navigate to the event page on each check"
    )
    parser.add_argument(
        "--number-of-contexts", type=int, default=1, help="The number of browser contexts to start"
    )
    
    args = parser.parse_args()


    print(f"🎫 Starting Ticket Checker for event: {args.event_id}, qty: {args.quantity}")
    print(f"⏱ Polling every {args.interval} seconds. Press Ctrl+C to stop.\n")
    print(f"Goto page on each check: {args.gotopage}")

    async with async_playwright() as playwright:
        unsuccessful_count = 0
        backoff_multiplier = 1

        try:
            contexts, profile_paths = await create_multi_contexts(args.number_of_contexts, playwright)
            await asyncio.sleep(30)

            curr_idx = 0
            curr_context = contexts[curr_idx]
            first_run = True
            try:
                while True:
                    try:
                        res = await safe_check_ticket_availability(curr_context, args.event_id, args.quantity, first_run)
                    except CheckFailed as e:
                        print(f"[ERROR] {e}")
                        unsuccessful_count += 1
                        for i in range(len(contexts)):
                            await close_context(contexts[i], profile_paths[i])
                        contexts, profile_paths = await create_multi_contexts(args.number_of_contexts, playwright)
                        sleep_base = args.interval * backoff_multiplier
                        sleep_interval = min(max(5, sleep_base + random.uniform(-5, 5)), 3600)
                        print("Going to sleep for 1 minute")
                        await asyncio.sleep(60)
                        continue

                    is_available = res is not None and res is not False
                    first_run = False

                    if is_available:
                        unsuccessful_count = 0
                        backoff_multiplier = 1
                    else:
                        unsuccessful_count += 1

                    await handle_ticket_status(
                        is_available,
                        args.event_id,
                        args.quantity,
                        args.gotopage,
                        unsuccessful_count == args.consec_fails,
                        res['id'] if res is not None else None)

                    # Adaptive backoff and jitter (unchanged idea)
                    sleep_base = args.interval * backoff_multiplier
                    sleep_interval = min(max(0, sleep_base + random.uniform(-0.4, 1.4)), 3600)
                    curr_idx = (curr_idx + 1) % args.number_of_contexts
                    curr_context = contexts[curr_idx]

                    # call handler correctly
                    if unsuccessful_count % args.consec_fails == 0 and unsuccessful_count != 0:
                        unsuccessful_count = 0
                    elif not is_available:
                        print(f"❌ No tickets | Sleep for {sleep_interval}s")

                    await asyncio.sleep(sleep_interval)
            
            except KeyboardInterrupt:
                print("\n[INFO] Stopped by user.")
            finally:
                for i in range(len(contexts)):
                    await close_context(contexts[i], profile_paths[i])
                print("[INFO] Browser closed cleanly.")
        except Exception as e:
            print(f"[ERROR] Failed to start browser/context: {e}")


if __name__ == "__main__":
    asyncio.run(main())
