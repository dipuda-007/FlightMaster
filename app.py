import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

from flask import Flask, jsonify, render_template, request
import pandas as pd
from amadeus import Client
from ml_engine import duration_to_minutes, select_best_flight  

app = Flask(__name__)


AMADEUS_CLIENT_ID = (os.getenv("AMADEUS_CLIENT_ID") or "").strip()
AMADEUS_CLIENT_SECRET = (os.getenv("AMADEUS_CLIENT_SECRET") or "").strip()

amadeus = Client(client_id=AMADEUS_CLIENT_ID, client_secret=AMADEUS_CLIENT_SECRET)


def _http_user_agent() -> str:
    
    return (os.getenv("FLIGHTMASTER_USER_AGENT") or "FlightMaster/1.0 (local dev)").strip()


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    from math import asin, cos, radians, sin, sqrt

    r = 6371.0
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    c = 2 * asin(sqrt(a))
    return r * c


def estimate_transport_cost_inr(distance_km: float) -> float:
    
    try:
        base = float(os.getenv("TRANSPORT_BASE_FARE_INR") or "60")
    except Exception:
        base = 60.0
    try:
        per_km = float(os.getenv("TRANSPORT_RATE_INR_PER_KM") or "14")
    except Exception:
        per_km = 14.0
    return round(base + max(0.0, float(distance_km)) * per_km, 2)


def osm_geocode(place: str) -> tuple[float, float] | None:
    if not place:
        return None
    try:
        import requests

        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": place, "format": "json", "limit": 1},
            headers={"User-Agent": _http_user_agent()},
            timeout=12,
        )
        if not resp.ok:
            return None
        results = resp.json() or []
        if not results:
            return None
        lat = float(results[0]["lat"])
        lon = float(results[0]["lon"])
        return lat, lon
    except Exception:
        return None


def osm_nearest_airport(lat: float, lon: float, radius_m: int = 200000) -> dict | None:
   
    try:
        import requests

        query = f"""
[out:json][timeout:25];
(
  nwr[\"aeroway\"=\"aerodrome\"](around:{int(radius_m)},{lat},{lon});
);
out center tags;
""".strip()

        resp = requests.post(
            "https://overpass-api.de/api/interpreter",
            data=query.encode("utf-8"),
            headers={"User-Agent": _http_user_agent(), "Content-Type": "text/plain; charset=utf-8"},
            timeout=25,
        )
        if not resp.ok:
            return None
        data = resp.json() if resp.content else {}
        elements = data.get("elements") or []
        if not elements:
            return None

        best = None
        best_dist = None
        for el in elements:
            tags = el.get("tags") or {}
            name = tags.get("name") or tags.get("official_name")
            el_lat = el.get("lat")
            el_lon = el.get("lon")
            center = el.get("center") or {}
            if el_lat is None or el_lon is None:
                el_lat = center.get("lat")
                el_lon = center.get("lon")
            if el_lat is None or el_lon is None:
                continue
            try:
                dist = haversine_km(float(lat), float(lon), float(el_lat), float(el_lon))
            except Exception:
                continue
            if best is None or (best_dist is not None and dist < best_dist) or best_dist is None:
                best = {
                    "name": name,
                    "iata": (tags.get("iata") or tags.get("iata_code") or ""),
                    "icao": (tags.get("icao") or ""),
                    "lat": float(el_lat),
                    "lon": float(el_lon),
                    "distance_km": round(dist, 2),
                }
                best_dist = dist

        return best
    except Exception:
        return None


def amadeus_nearest_airport_by_coords(lat: float, lon: float, radius_km: int = 500) -> dict | None:
    
    try:
        resp = amadeus.reference_data.locations.airports.get(
            latitude=float(lat),
            longitude=float(lon),
            radius=int(radius_km),
        )
        airports = resp.data or []
        for a in airports:
            code = a.get("iataCode")
            if code:
                geo = a.get("geoCode") or {}
                return {
                    "iata": code,
                    "name": a.get("name", "Nearby Airport"),
                    "city": (a.get("address") or {}).get("cityName", ""),
                    "source": "amadeus_nearby_coords",
                    "nearby_to": {"latitude": float(lat), "longitude": float(lon)},
                    "airport_lat": geo.get("latitude"),
                    "airport_lon": geo.get("longitude"),
                }
    except Exception:
        return None
    return None


def google_geocode(place: str) -> tuple[float, float] | None:
    api_key = (os.getenv("GOOGLE_MAPS_API_KEY") or "").strip()
    if not api_key or not place:
        return None

    try:
        import requests

        resp = requests.get(
            "https://maps.googleapis.com/maps/api/geocode/json",
            params={"address": place, "key": api_key},
            timeout=12,
        )
        data = resp.json() if resp.ok else {}
        results = data.get("results") or []
        if not results:
            return None
        loc = (results[0].get("geometry") or {}).get("location") or {}
        lat = loc.get("lat")
        lng = loc.get("lng")
        if isinstance(lat, (int, float)) and isinstance(lng, (int, float)):
            return float(lat), float(lng)
    except Exception:
        return None
    return None


def google_nearest_airport_name(lat: float, lon: float) -> str | None:
    api_key = (os.getenv("GOOGLE_MAPS_API_KEY") or "").strip()
    if not api_key:
        return None

    try:
        import requests

        resp = requests.get(
            "https://maps.googleapis.com/maps/api/place/nearbysearch/json",
            params={
                "location": f"{lat},{lon}",
                "rankby": "distance",
                "type": "airport",
                "key": api_key,
            },
            timeout=12,
        )
        data = resp.json() if resp.ok else {}
        results = data.get("results") or []
        if not results:
            return None
        name = results[0].get("name")
        return name if isinstance(name, str) and name.strip() else None
    except Exception:
        return None


def resolve_iata_from_airport_name(airport_name: str) -> dict | None:
    if not airport_name:
        return None
    try:
        response = amadeus.reference_data.locations.get(keyword=airport_name, subType="AIRPORT")
        items = response.data or []
        for item in items:
            if item.get("subType") == "AIRPORT" and item.get("iataCode"):
                return {
                    "iata": item.get("iataCode", ""),
                    "name": item.get("name", airport_name),
                    "city": item.get("address", {}).get("cityName", ""),
                    "source": "google_nearby",
                    "google_airport_name": airport_name,
                }
    except Exception:
        return None
    return None


def save_last_search(payload: dict) -> None:
    data_dir = Path(__file__).resolve().parent / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    out_path = data_dir / "last_search.json"
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def get_nearby_airports(keyword: str, limit: int = 5):
    """Return a short list of airport/city matches for display."""
    response = amadeus.reference_data.locations.get(keyword=keyword, subType="AIRPORT,CITY")
    items = response.data or []
    airports = [i for i in items if i.get("subType") == "AIRPORT"]
    cities = [i for i in items if i.get("subType") == "CITY"]
    merged = (airports + cities)[:limit]
    return [{"iataCode": i.get("iataCode"), "name": i.get("name"), "subType": i.get("subType")} for i in merged]


def build_comparison(flights: list[dict]) -> dict | None:
    if not flights:
        return None

    enriched: list[dict] = []
    prices: list[float] = []
    durations: list[int] = []

    for flight in flights:
        flight_copy = dict(flight)

        price = flight_copy.get("price")
        if isinstance(price, (int, float)):
            prices.append(float(price))

        duration_raw = flight_copy.get("duration")
        duration_min = None
        if isinstance(duration_raw, str) and duration_raw:
            try:
                duration_min = int(duration_to_minutes(duration_raw))
                durations.append(duration_min)
            except Exception:
                duration_min = None

        flight_copy["duration_min"] = duration_min
        enriched.append(flight_copy)

    if not prices:
        return None

    price_min = min(prices)
    price_max = max(prices)
    price_avg = sum(prices) / len(prices)

    duration_min = min(durations) if durations else None
    duration_max = max(durations) if durations else None
    duration_avg = (sum(durations) / len(durations)) if durations else None

    def pct(value: float | int | None, min_value: float | int | None, max_value: float | int | None) -> float:
        if value is None or min_value is None or max_value is None:
            return 0.0
        if max_value <= min_value:
            return 100.0
        return round(((value - min_value) / (max_value - min_value)) * 100.0, 1)

    for flight in enriched:
        flight["price_pct"] = pct(flight.get("price"), price_min, price_max)
        flight["duration_pct"] = pct(flight.get("duration_min"), duration_min, duration_max)

    cheapest = min(enriched, key=lambda f: f.get("price", float("inf")))
    fewest_stops = min(enriched, key=lambda f: f.get("stops", float("inf")))
    fastest = None
    if durations:
        fastest = min((f for f in enriched if isinstance(f.get("duration_min"), int)), key=lambda f: f["duration_min"], default=None)

    return {
        "count": len(enriched),
        "currency": (enriched[0].get("currency") or "INR"),
        "price": {"min": round(price_min, 2), "max": round(price_max, 2), "avg": round(price_avg, 2)},
        "duration": {
            "min": int(duration_min) if duration_min is not None else None,
            "max": int(duration_max) if duration_max is not None else None,
            "avg": int(round(duration_avg)) if duration_avg is not None else None,
        },
        "cheapest": cheapest,
        "fastest": fastest,
        "fewest_stops": fewest_stops,
        "flights": enriched,
    }


def parse_date_yyyy_mm_dd(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d")


def iter_dates_inclusive(start_date: datetime, end_date: datetime):
    current = start_date
    while current <= end_date:
        yield current
        current += timedelta(days=1)


@app.route("/")
def home():
    from_value = (request.args.get("from") or "").strip()
    to_value = (request.args.get("to") or "").strip()
    date_start_value = (request.args.get("date_start") or request.args.get("date") or "").strip()
    date_end_value = (request.args.get("date_end") or "").strip()
    passengers_raw = (request.args.get("passengers") or "1").strip()

    try:
        passengers_value = int(passengers_raw)
    except Exception:
        passengers_value = 1
    passengers_value = max(1, min(passengers_value, 9))

    has_trip = bool(from_value or to_value or date_start_value or date_end_value)

    origin_info = None
    destination_info = None
    nearby_from = []
    nearby_to = []
    flights = []
    best_flight = None
    comparison = None
    ground = None
    api_error = None

   
    if from_value and to_value and date_start_value:
        try:
            origin_info = get_airport_info(from_value)
            destination_info = get_airport_info(to_value)
            nearby_from = get_nearby_airports(from_value, limit=5)
            nearby_to = get_nearby_airports(to_value, limit=5)

            origin = origin_info.get("iata") or ""
            destination = destination_info.get("iata") or ""
            if not origin or not destination:
                raise RuntimeError("Could not resolve nearest airports")

            
            def compute_ground(place_label: str, airport_info: dict) -> dict | None:
                coords = osm_geocode(place_label)
                if not coords:
                    return None
                place_lat, place_lon = coords

                a_lat = airport_info.get("airport_lat")
                a_lon = airport_info.get("airport_lon")
                if not isinstance(a_lat, (int, float)) or not isinstance(a_lon, (int, float)):
                   
                    near = amadeus_nearest_airport_by_coords(place_lat, place_lon)
                    if near and isinstance(near.get("airport_lat"), (int, float)) and isinstance(near.get("airport_lon"), (int, float)):
                        a_lat = near.get("airport_lat")
                        a_lon = near.get("airport_lon")
                if not isinstance(a_lat, (int, float)) or not isinstance(a_lon, (int, float)):
                    return None

                km = round(haversine_km(float(place_lat), float(place_lon), float(a_lat), float(a_lon)), 2)
                return {
                    "distance_km": km,
                    "estimated_cost_inr": estimate_transport_cost_inr(km),
                }

            ground = {
                "origin": compute_ground(from_value, origin_info),
                "destination": compute_ground(to_value, destination_info),
            }

            start_dt = parse_date_yyyy_mm_dd(date_start_value)
            end_dt = parse_date_yyyy_mm_dd(date_end_value) if date_end_value else start_dt

            if end_dt < start_dt:
                raise RuntimeError("End date must be on or after start date")

            day_count = (end_dt - start_dt).days + 1
            if day_count > 31:
                raise RuntimeError("Date range too large. Please choose a range of 31 days or less")

            flights = []
            for dt in iter_dates_inclusive(start_dt, end_dt):
                travel_date = dt.strftime("%Y-%m-%d")
                flights.extend(get_flights(origin, destination, travel_date, adults=passengers_value))

            if flights:
                best_flight = select_best_flight(pd.DataFrame(flights))
                comparison = build_comparison(flights)
            else:
                best_flight = {}
                comparison = None

            save_last_search(
                {
                    "timestamp": int(time.time()),
                    "input": {
                        "from": from_value,
                        "to": to_value,
                        "date_start": date_start_value,
                        "date_end": date_end_value or date_start_value,
                        "passengers": passengers_value,
                    },
                    "origin": origin_info,
                    "destination": destination_info,
                    "ground": ground,
                    "nearby": {"from": nearby_from, "to": nearby_to},
                    "flights": flights,
                    "best_flight": best_flight,
                }
            )
        except Exception as exc:
            api_error = str(exc)

    return render_template(
        "index.html",
        from_value=from_value,
        to_value=to_value,
        date_start_value=date_start_value,
        date_end_value=date_end_value,
        passengers_value=passengers_value,
        has_trip=has_trip,
        origin_info=origin_info,
        destination_info=destination_info,
        nearby_from=nearby_from,
        nearby_to=nearby_to,
        best_flight=best_flight,
        flights=flights,
        comparison=comparison,
        ground=ground,
        api_error=api_error,
    )


def get_airport_info(city_name):
    try:
        response = amadeus.reference_data.locations.get(
            keyword=city_name,
            subType="AIRPORT,CITY"
        )

        items = response.data or []

        for item in items:
            if item.get("subType") == "AIRPORT":
                geo = item.get("geoCode") or {}
                return {
                    "iata": item.get("iataCode", ""),
                    "name": item.get("name", "Unknown Airport"),
                    "city": item.get("address", {}).get("cityName", city_name),
                    "source": "direct",
                    "airport_lat": geo.get("latitude"),
                    "airport_lon": geo.get("longitude"),
                }

        city_item = next(
            (
                i
                for i in items
                if i.get("subType") == "CITY" and isinstance(i.get("geoCode"), dict)
            ),
            None,
        )
        if city_item:
            geo = city_item.get("geoCode") or {}
            lat = geo.get("latitude")
            lon = geo.get("longitude")
            if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
                try:
                    airports_resp = amadeus.reference_data.locations.airports.get(
                        latitude=lat,
                        longitude=lon,
                        radius=500,
                    )
                    airports = airports_resp.data or []
                   
                    for a in airports:
                        if a.get("iataCode"):
                            a_geo = a.get("geoCode") or {}
                            return {
                                "iata": a.get("iataCode", ""),
                                "name": a.get("name", "Nearby Airport"),
                                "city": city_item.get("address", {}).get("cityName", city_name) or city_name,
                                "source": "nearby",
                                "nearby_to": {
                                    "place": city_item.get("name") or city_name,
                                    "latitude": lat,
                                    "longitude": lon,
                                },
                                "airport_lat": a_geo.get("latitude"),
                                "airport_lon": a_geo.get("longitude"),
                            }
                except Exception:
                    pass

     
        coords = google_geocode(city_name)
        if coords:
            lat, lon = coords
            airport_name = google_nearest_airport_name(lat, lon)
            if airport_name:
                resolved = resolve_iata_from_airport_name(airport_name)
                if resolved and resolved.get("iata"):
                    resolved["nearby_to"] = {"place": city_name, "latitude": lat, "longitude": lon}
                    return resolved

       
        coords = osm_geocode(city_name)
        if coords:
            lat, lon = coords

            amadeus_near = amadeus_nearest_airport_by_coords(lat, lon)
            if amadeus_near and amadeus_near.get("iata"):
                amadeus_near["nearby_to"] = {"place": city_name, "latitude": lat, "longitude": lon}
                return amadeus_near

            nearest = osm_nearest_airport(lat, lon)
            if nearest:
               
                if nearest.get("iata"):
                    return {
                        "iata": nearest.get("iata") or "",
                        "name": nearest.get("name") or "Nearby Airport",
                        "city": city_name,
                        "source": "osm_nearby",
                        "nearby_to": {"place": city_name, "latitude": lat, "longitude": lon},
                        "distance_km": nearest.get("distance_km"),
                        "airport_lat": nearest.get("lat"),
                        "airport_lon": nearest.get("lon"),
                    }
                if nearest.get("name"):
                    resolved = resolve_iata_from_airport_name(str(nearest.get("name")))
                    if resolved and resolved.get("iata"):
                        resolved["source"] = "osm_nearby"
                        resolved["nearby_to"] = {"place": city_name, "latitude": lat, "longitude": lon}
                        resolved["distance_km"] = nearest.get("distance_km")
                        return resolved

        
        item = items[0]
        return {
            "iata": item.get("iataCode", ""),
            "name": item.get("name", "Unknown Airport"),
            "city": item.get("address", {}).get("cityName", city_name),
            "source": "fallback",
        }

    except Exception:
       
        coords = osm_geocode(city_name)
        if coords:
            lat, lon = coords

            amadeus_near = amadeus_nearest_airport_by_coords(lat, lon)
            if amadeus_near and amadeus_near.get("iata"):
                amadeus_near["nearby_to"] = {"place": city_name, "latitude": lat, "longitude": lon}
                return amadeus_near

            nearest = osm_nearest_airport(lat, lon)
            if nearest:
                if nearest.get("iata"):
                    return {
                        "iata": nearest.get("iata") or "",
                        "name": nearest.get("name") or "Nearby Airport",
                        "city": city_name,
                        "source": "osm_nearby",
                        "nearby_to": {"place": city_name, "latitude": lat, "longitude": lon},
                        "distance_km": nearest.get("distance_km"),
                        "airport_lat": nearest.get("lat"),
                        "airport_lon": nearest.get("lon"),
                    }
                if nearest.get("name"):
                    resolved = resolve_iata_from_airport_name(str(nearest.get("name")))
                    if resolved and resolved.get("iata"):
                        resolved["source"] = "osm_nearby"
                        resolved["nearby_to"] = {"place": city_name, "latitude": lat, "longitude": lon}
                        resolved["distance_km"] = nearest.get("distance_km")
                        return resolved

      
        return {
            "iata": "",
            "name": "Unknown Airport",
            "city": city_name,
            "source": "error",
        }

def get_flights(origin, destination, date, adults: int = 1):
    flights = []

    adults = max(1, min(int(adults or 1), 9))

    
    try:
        response = amadeus.shopping.flight_offers_search.get(
            originLocationCode=origin,
            destinationLocationCode=destination,
            departureDate=date,
            adults=adults,
            max=10, 
            currencyCode="INR"  
        )

       
        for offer in (response.data or []):
            itinerary = offer.get("itineraries", [])[0]
            segments = itinerary.get("segments", [])

            first_segment = segments[0] if segments else {}
            carrier = first_segment.get("carrierCode")
            number = first_segment.get("number")
            flight_number = None
            if carrier and number:
                flight_number = f"{carrier}{number}"

            
            price_raw = (offer.get("price") or {}).get("total")
            try:
                price_val = float(price_raw)
            except Exception:
                price_val = None

            flights.append({
                "date": date,
                "price": price_val,
                "currency": (offer.get("price") or {}).get("currency") or "INR",
                "duration": itinerary.get("duration"),  
                "stops": max(0, len(segments) - 1),
                "airline": carrier,
                "flight_number": flight_number,
            })

    except Exception as exc:
        app.logger.error("Error fetching flights from Amadeus: %s", exc)
      
        return []

    return flights

@app.route("/search", methods=["POST"])
def search():
    try:
        data = request.json or {}
        from_city = (data.get("from") or "").strip()
        to_city = (data.get("to") or "").strip()
        date = (data.get("date") or "").strip()
        date_end = (data.get("date_end") or "").strip()
        passengers = int(data.get("passengers", 1))
        passengers = max(1, min(passengers, 9))
        flexible_days = int(data.get("flexible_days", 0)) 

        if not from_city or not to_city or not date:
            return jsonify({"ok": False, "error": "Missing required fields: from, to, date"}), 400

        origin_info = get_airport_info(from_city)
        destination_info = get_airport_info(to_city)

        origin = origin_info.get("iata", "")
        destination = destination_info.get("iata", "")

        if not origin or not destination:
            return jsonify({"ok": False, "error": "Could not resolve origin or destination IATA codes"}), 422

        all_flights = []

        if date_end:
            start_dt = parse_date_yyyy_mm_dd(date)
            end_dt = parse_date_yyyy_mm_dd(date_end)
            if end_dt < start_dt:
                start_dt, end_dt = end_dt, start_dt
            for dt in iter_dates_inclusive(start_dt, end_dt):
                travel_date = dt.strftime("%Y-%m-%d")
                all_flights.extend(get_flights(origin, destination, travel_date, adults=passengers))
        else:
            
            base_date = datetime.strptime(date, "%Y-%m-%d")
            for i in range(-flexible_days, flexible_days + 1):
                travel_date = (base_date + timedelta(days=i)).strftime("%Y-%m-%d")
                all_flights.extend(get_flights(origin, destination, travel_date, adults=passengers))

       
        all_flights = [f for f in all_flights if f.get("price") is not None]

       
        if all_flights:
            flights_df = pd.DataFrame(all_flights)
            best_flight = select_best_flight(flights_df)
        else:
            best_flight = {}

      
        save_last_search(
            {
                "timestamp": int(time.time()),
                "input": {
                    "from": from_city,
                    "to": to_city,
                    "date_start": date,
                    "date_end": date_end or date,
                    "passengers": passengers,
                },
                "origin": origin_info,
                "destination": destination_info,
                "best_flight": best_flight,
            }
        )

        return jsonify({
            "origin": origin_info,
            "destination": destination_info,
            "best_flight": best_flight
        })
    except Exception as exc:
        app.logger.exception("Unhandled error in /search")
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/last-search")
def last_search_api():
    out_path = Path(__file__).resolve().parent / "data" / "last_search.json"
    if not out_path.exists():
        return {"ok": False, "error": "No saved search yet"}, 404
    return json.loads(out_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=8000)
