"""Local-only GPS simulator that exercises the secure driver tracking endpoints."""
import os
import time
import math
import requests
from dotenv import load_dotenv

load_dotenv()
api=os.getenv("API_URL","http://localhost:5000").rstrip("/")
token=os.getenv("TRANSITIQ_DEMO_TRACKING_TOKEN","").strip()
otp=os.getenv("TRANSITIQ_DEMO_TRACKING_OTP","").strip()
if not token or len(otp)!=6:
    raise SystemExit("Run python seed.py and set TRANSITIQ_DEMO_TRACKING_TOKEN and TRANSITIQ_DEMO_TRACKING_OTP in backend/.env first.")

device_id=os.urandom(24).hex()
verify=requests.post(f"{api}/api/driver-tracking/{token}/verify",
    json={"otp":otp,"device_id":device_id},timeout=10)
verify.raise_for_status()
headers={"X-Tracking-Device":device_id}
info=requests.get(f"{api}/api/driver-tracking/{token}",headers=headers,timeout=10)
info.raise_for_status()
if info.json().get("status")=="assigned":
    start=requests.post(f"{api}/api/driver-tracking/{token}/start",json={},headers=headers,timeout=10)
    start.raise_for_status()

i=0
interval_seconds=max(5.0,float(os.getenv("GPS_SIMULATOR_INTERVAL_SECONDS","7")))
print(f"Secure GPS simulation running every {interval_seconds:g}s; Ctrl+C to stop.")
while True:
    lat=16.5062+0.018*math.sin(i/18)
    lng=80.6480-0.00012*i+0.008*math.cos(i/18)
    payload={"lat":lat,"lng":lng,"speed_kph":35+12*math.sin(i/7),"heading":180}
    response=requests.post(f"{api}/api/driver-tracking/{token}/location",json=payload,headers=headers,timeout=10)
    response.raise_for_status()
    print(response.json())
    i+=1
    time.sleep(interval_seconds)
