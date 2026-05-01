from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta
from typing import Dict, Any, List
from zoneinfo import ZoneInfo

import requests
from flask import Flask, render_template, request, redirect, url_for, jsonify

app = Flask(__name__)

SETTINGS_FILE = os.path.join(os.path.dirname(__file__), "settings.json")


# ---------------------------
# Settings helpers
# ---------------------------
def load_settings() -> Dict[str, Any]:
    default = {
        "location_name": "London, England, United Kingdom",
        "lat": 51.5074,
        "lon": -0.1278,
        "timezone": "Europe/London",
        "method": 2,   # Aladhan calculation method
        "school": 0,   # 0=Standard, 1=Hanafi (madhab for Asr)
    }
    if not os.path.exists(SETTINGS_FILE):
        return default
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)

        # Merge defaults so missing keys never break app
        for k, v in default.items():
            data.setdefault(k, v)

        # Coerce types
        data["lat"] = float(data.get("lat", default["lat"]))
        data["lon"] = float(data.get("lon", default["lon"]))
        data["method"] = int(data.get("method", default["method"]))
        data["school"] = int(data.get("school", default["school"]))

        # Clamp school to 0/1
        data["school"] = 1 if data["school"] == 1 else 0

        return data
    except Exception:
        return default


def save_settings(
    location_name: str,
    lat: float,
    lon: float,
    timezone: str | None = None,
    method: int = 2,
    school: int = 0,
) -> None:
    payload = {
        "location_name": str(location_name).strip(),
        "lat": float(lat),
        "lon": float(lon),
        "timezone": str(timezone).strip() if timezone else "",
        "method": int(method),
        "school": 1 if int(school) == 1 else 0,
    }
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


# ---------------------------
# Open-Meteo geocoding
# ---------------------------
def geocode_open_meteo(query: str, count: int = 7) -> List[Dict[str, Any]]:
    url = "https://geocoding-api.open-meteo.com/v1/search"
    params = {
        "name": query,
        "count": count,
        "language": "en",
        "format": "json",
    }
    r = requests.get(url, params=params, timeout=10)
    r.raise_for_status()
    data = r.json()

    results = data.get("results") or []
    cleaned: List[Dict[str, Any]] = []

    for item in results:
        name = item.get("name") or ""
        admin1 = item.get("admin1") or ""
        country = item.get("country") or ""
        timezone = item.get("timezone") or ""

        parts = [p for p in [name, admin1, country] if p]
        display = ", ".join(parts) if parts else name

        cleaned.append({
            "display_name": display,
            "lat": item.get("latitude"),
            "lon": item.get("longitude"),
            "timezone": timezone,
        })

    return cleaned


# ---------------------------
# Prayer times by coordinates
# ---------------------------
def fetch_prayer_times_by_coords(
    lat: float,
    lon: float,
    method: int = 2,
    school: int = 0,
    for_date: date | None = None,
) -> Dict[str, str]:
    """
    Aladhan timings endpoint by coords.
    school: 0=Standard (Shafi'i/Maliki/Hanbali), 1=Hanafi (affects Asr).
    """
    if for_date is not None:
        url = f"https://api.aladhan.com/v1/timings/{for_date.strftime('%d-%m-%Y')}"
    else:
        url = "https://api.aladhan.com/v1/timings"
    params = {
        "latitude": lat,
        "longitude": lon,
        "method": method,
        "school": 1 if int(school) == 1 else 0,
    }
    r = requests.get(url, params=params, timeout=10)
    r.raise_for_status()
    payload = r.json()

    timings = payload["data"]["timings"]
    keep = ["Fajr", "Dhuhr", "Asr", "Maghrib", "Isha", "Sunrise"]

    cleaned: Dict[str, str] = {}
    for k in keep:
        if k in timings:
            cleaned[k] = str(timings[k]).split(" ")[0]
    return cleaned


# ---------------------------
# Routes
# ---------------------------
@app.route("/")
def index():
    s = load_settings()
    location_name = s.get("location_name", "Location")
    lat = float(s.get("lat"))
    lon = float(s.get("lon"))
    method = int(s.get("method", 2))
    school = int(s.get("school", 0))

    tz_name = s.get("timezone") or "UTC"
    try:
        tz = ZoneInfo(str(tz_name))
    except Exception:
        tz = ZoneInfo("UTC")

    today = datetime.now(tz).date()
    tomorrow = today + timedelta(days=1)

    error_msg = None
    try:
        timings = fetch_prayer_times_by_coords(lat, lon, method, school, for_date=today)
    except Exception:
        error_msg = "Could not load prayer times (offline or API issue)."
        timings = {
            "Fajr": "—",
            "Dhuhr": "—",
            "Asr": "—",
            "Maghrib": "—",
            "Isha": "—",
            "Sunrise": "—",
        }
        tomorrow_timings = dict(timings)
    else:
        try:
            tomorrow_timings = fetch_prayer_times_by_coords(lat, lon, method, school, for_date=tomorrow)
        except Exception:
            tomorrow_timings = dict(timings)

    return render_template(
        "index.html",
        page="index",
        city=location_name,
        timings=timings,
        tomorrow_timings=tomorrow_timings,
        today_date=today.isoformat(),
        tomorrow_date=tomorrow.isoformat(),
        error_msg=error_msg,
    )


@app.route("/settings", methods=["GET", "POST"])
def settings_page():
    s = load_settings()

    if request.method == "POST":
        location_name = (request.form.get("location_name") or "").strip()
        lat = request.form.get("lat")
        lon = request.form.get("lon")
        timezone = (request.form.get("timezone") or "").strip()

        # New: madhab/school
        school = request.form.get("school", str(s.get("school", 0)))

        if not location_name or lat is None or lon is None:
            return render_template(
                "settings.html",
                page="settings",
                selected_name=s.get("location_name", ""),
                selected_school=int(s.get("school", 0)),
                error="Please search and select a location from the list.",
            )

        try:
            lat_f = float(lat)
            lon_f = float(lon)
            school_i = 1 if int(school) == 1 else 0
        except ValueError:
            return render_template(
                "settings.html",
                page="settings",
                selected_name=s.get("location_name", ""),
                selected_school=int(s.get("school", 0)),
                error="Invalid selection. Please select again.",
            )

        save_settings(
            location_name=location_name,
            lat=lat_f,
            lon=lon_f,
            timezone=timezone,
            method=int(s.get("method", 2)),
            school=school_i,
        )
        return redirect(url_for("index"))

    return render_template(
        "settings.html",
        page="settings",
        selected_name=s.get("location_name", ""),
        selected_school=int(s.get("school", 0)),
        error=None,
    )


@app.route("/api/geocode")
def api_geocode():
    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify({"results": []})

    try:
        results = geocode_open_meteo(q, count=7)
        results = [r for r in results if r.get("lat") is not None and r.get("lon") is not None]
        return jsonify({"results": results})
    except Exception:
        return jsonify({"results": []})


@app.route("/api/timings")
def api_timings():
    date_str = (request.args.get("date") or "").strip()
    if not date_str:
        return jsonify({"error": "Missing date parameter. Use YYYY-MM-DD."}), 400

    try:
        req_date = datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"error": "Invalid date format. Use YYYY-MM-DD."}), 400

    s = load_settings()
    lat = float(s.get("lat"))
    lon = float(s.get("lon"))
    method = int(s.get("method", 2))
    school = int(s.get("school", 0))

    try:
        timings = fetch_prayer_times_by_coords(lat, lon, method, school, for_date=req_date)
        return jsonify({
            "date": req_date.isoformat(),
            "timings": timings,
        })
    except Exception:
        return jsonify({"error": "Could not load prayer times for this date."}), 503


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001, debug=False)
