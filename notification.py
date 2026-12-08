import requests

# Your unique secret key from the Pushcut app

def send_alert(topic, dynamic_url, message="There is a ticket available!"):
    try:
        requests.post(
            f"https://ntfy.sh/{topic}",
            data=message.encode("utf-8"),
            headers={"Title": "Ticket Alert!", "Click": dynamic_url, "Priority": "high"},
            timeout=10,
        )
    except Exception as e:
        print(f"[WARN] Notification failed: {e}")

if __name__ == "__main__":
    send_alert("justin_tm_ep_alerts", "https://www.google.com")