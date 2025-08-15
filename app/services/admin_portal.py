from typing import Optional
import json
import httpx
from app.config.settings import ADMIN_PORTAL_KEYS

def parse_phone_number(s: str) -> Optional[str]:
    try:
        if s is None: return None
        all_numbers = ""
        for char in s:
            if char == " ": continue
            if char == "+": continue
            all_numbers = all_numbers + char
        
        phone_10_digits = all_numbers[::-1][0:10][::-1]
        country_code = all_numbers[:-10]

        if len(all_numbers) == 13 and all_numbers.startswith("521"):
            country_code = country_code[:-1]

        return country_code, phone_10_digits
    except:
        return None


async def send_call(payload: dict):
    headers = {
        "Content-Type": "application/json"
    }
    
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(f"{ADMIN_PORTAL_KEYS['admin_api_endpoint']}/new", json=payload, headers=headers)
            
            if response.status_code == 200:
                parsed_res = response.json()
                return parsed_res

            else:
                print(f"❌ Post send_call failed ({response.status_code}): {response.text}")
                return None
                
    except Exception as e:
        print(f"❌ Exception post send_call: {e}")
        return None


async def send_call_to_admin_portal(
    customer_phone_number: Optional[str],
    restaurant_id: str
) -> Optional[str]:
    try:
        """Send msg to admin portal"""
        if ADMIN_PORTAL_KEYS["admin_api_key"] is None:
            print("[ERROR]: No ADMIN_API_KEY")
            return
        if ADMIN_PORTAL_KEYS["admin_api_endpoint"] is None:
            print("[ERROR]: No ADMIN_API_ENDPOINT")
            return

        if restaurant_id is None:
            return

        local_customer_phone_country_code = None
        local_customer_phone_number = None

        try:
            local_customer_phone_country_code, local_customer_phone_number = parse_phone_number(customer_phone_number)
        except:
            pass

        print(f"[LOG]: restaurant_id: {restaurant_id}")
        print(f"[LOG]: customer_phone_country_code: {local_customer_phone_country_code}")
        print(f"[LOG]: customer_phone_number: {local_customer_phone_number}")

        payload = {
            "customer_phone_country_code": local_customer_phone_country_code,
            "customer_phone_number": local_customer_phone_number,
            "restaurant_id": restaurant_id,
            "key": ADMIN_PORTAL_KEYS["admin_api_key"]
        }

        response = await send_call(payload)
        print("[LOG]: send_call_to_admin_portal")
        
        data = response.get("data", None)
        call_uid = None

        if data is not None:
            call_uid = data.get("call_uid", None)

        return call_uid

    except:
        return None


async def complete_call(payload: dict):
    headers = {
        "Content-Type": "application/json"
    }
    
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.put(f"{ADMIN_PORTAL_KEYS['admin_api_endpoint']}/content", json=payload, headers=headers)
            
            if response.status_code == 200:
                parsed_res = response.json()
                return parsed_res

            else:
                print(f"❌ Post complete_call failed ({response.status_code}): {response.text}")
                return None
                
    except Exception as e:
        print(f"❌ Exception post complete_call: {e}")
        return None


async def complete_call_to_admin_portal(
    uid: str,
    content: str
):
    try:
        """Send msg to admin portal"""
        if ADMIN_PORTAL_KEYS["admin_api_key"] is None:
            print("[ERROR]: No ADMIN_API_KEY")
            return
        if ADMIN_PORTAL_KEYS["admin_api_endpoint"] is None:
            print("[ERROR]: No ADMIN_API_ENDPOINT")
            return

        if uid is None:
            return

        if content is None:
            return

        print(f"[LOG]: uid: {uid}")
        print(f"[LOG]: content: {content}")

        payload = {
            "uid": uid,
            "content": json.dumps(content),
            "key": ADMIN_PORTAL_KEYS["admin_api_key"]
        }

        response = await complete_call(payload)
        print("[LOG]: complete_call_to_admin_portal")
        print(response)
    except:
        pass
