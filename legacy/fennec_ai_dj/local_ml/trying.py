import requests, time, os
from dotenv import load_dotenv

load_dotenv()
CLIENT_ID     = os.getenv("SPOTIFY_CLIENT_ID")
CLIENT_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET")

# get a fresh token
r = requests.post(
    "https://accounts.spotify.com/api/token",
    data={"grant_type":"client_credentials"},
    auth=(CLIENT_ID, CLIENT_SECRET)
)
r.raise_for_status()
token = r.json()["access_token"]
headers = {"Authorization": f"Bearer {token}"}

track_id  = "3n3Ppam7vgaVa1iaRUc9Lp"  # e.g. a known hit
artist_res = requests.get(
    f"https://api.spotify.com/v1/tracks/{track_id}",
    headers=headers
)
artist_res.raise_for_status()
artist_id = artist_res.json()["artists"][0]["id"]

genres_res = requests.get(
    f"https://api.spotify.com/v1/artists/{artist_id}",
    headers=headers
)
print("HTTP:", genres_res.status_code)
print("Genres:", genres_res.json().get("genres", []))
