# FlightMaster — Hackathon Project
problem Statement 1: Intelligent Flight Selection with Flexible Dates

Brief overview
- FlightMaster is a small flight-recommendation web app that accepts user input (city/airport and travel date), finds nearby airports, fetches flight offers from the Amadeus API, and recommends a best flight using a simple explainable ML scoring function.

**System architecture**
- Frontend: `templates/index.html` (Flask Jinja2 template)
- Backend: `app.py` (Flask) — routes, API handlers, Amadeus and geocoding logic, ground-transfer cost estimates
- ML: `ml_engine.py` — ranking logic (`select_best_flight`) using price, duration and stops
- Persistence: `data/last_search.json` (stores last search output)

High-level flow:

Browser -> Flask (`app.py`) -> Amadeus API / OpenStreetMap / Google Maps -> ML (`ml_engine.py`) -> Saved JSON

**Tools & technologies**
- Python 3.10+
- Flask
- pandas
- amadeus (Amadeus Python SDK)
- requests

The required packages are listed in `requirements.txt`.

**API (summary)**
- `GET /` — Web UI (form for user input)
- `POST /search` — Backend API (JSON input)
  - Example input: `{ "from": "Dhaka", "to": "Chittagong", "date": "2025-01-10", "date_end": "2025-01-12", "passengers": 1, "flexible_days": 0 }`
  - Response: `{ "origin": {...}, "destination": {...}, "best_flight": {...} }` — `best_flight` comes from `ml_engine.select_best_flight()`
- `GET /api/last-search` — Returns the last saved search JSON (404 if none)

**ML summary**
- `ml_engine.py` contains `duration_to_minutes()` and `select_best_flight()`.
- The selection uses normalized price and duration plus penalties for extra stops and weekend travel to compute a score; the flight with the lowest score is chosen and a human-readable reason is returned.

**Environment variables**
- `AMADEUS_CLIENT_ID` — Amadeus client ID (required)
- `AMADEUS_CLIENT_SECRET` — Amadeus client secret (required)
- `GOOGLE_MAPS_API_KEY` — Optional: for Google geocoding / places lookups
- `FLIGHTMASTER_USER_AGENT` — Optional: User-Agent used for OSM/Overpass requests
- `TRANSPORT_BASE_FARE_INR`, `TRANSPORT_RATE_INR_PER_KM` — Optional: ground transfer cost configuration

**Run (quick steps)**
1. Create and activate a virtual environment (example, PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

2. Install dependencies:

```powershell
pip install -r requirements.txt
```

3. Set environment variables (PowerShell example):

```powershell
$env:AMADEUS_CLIENT_ID = "<your_id>"
$env:AMADEUS_CLIENT_SECRET = "<your_secret>"
# Optional: $env:GOOGLE_MAPS_API_KEY = "<your_key>"
```

4. Run the app:

```powershell
python app.py
# The app listens on http://localhost:8000 by default
```

5. Open `http://localhost:8000` in your browser.







video link : https://drive.google.com/drive/folders/1L0ChXfiWmzRtKGBYQW8QUSgJG-xu8Jk8


