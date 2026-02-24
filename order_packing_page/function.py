import polars as pl
import json
import os
import requests
import json
import time
import polars as pl
import bcrypt
import pybase64
import os
import shutil
import urllib
from datetime import datetime, timedelta


def get_token(client_id, client_secret, type_="SELF") -> str:
    timestamp = str(int((time.time() - 3) * 1000))
    pwd = f"{client_id}_{timestamp}"
    hashed = bcrypt.hashpw(pwd.encode("utf-8"), client_secret.encode("utf-8"))
    client_secret_sign = pybase64.standard_b64encode(hashed).decode("utf-8")
    headers = {"content-type": "application/x-www-form-urlencoded"}
    data_ = {
        "client_id": client_id,
        "timestamp": timestamp,
        "client_secret_sign": client_secret_sign,
        "grant_type": "client_credentials",
        "type": type_,
    }
    query = urllib.parse.urlencode(data_)
    url = "https://api.commerce.naver.com/external/v1/oauth2/token?" + query
    res = requests.post(url=url, headers=headers)
    res_data = res.json()
    if "access_token" in res_data:
        return res_data["access_token"]
    else:
        print(f"Token Error: {res_data}")
        return ""


def get_order_list(token, date_from: str, date_to: str, types: str):
    headers = {"Authorization": token}
    url = "https://api.commerce.naver.com/external/v1/pay-order/seller/product-orders/last-changed-statuses"
    data_list = []

    # setting date range
    start_date = datetime.strptime(date_from, "%Y-%m-%d").date() # parse
    end_date = datetime.strptime(date_to, "%Y-%m-%d").date()
    delta = end_date - start_date
    # print(f"delta: {delta}")
    date_range = [
        datetime.strftime(start_date + timedelta(days=i), "%Y-%m-%d") # string format
        for i in range(delta.days + 1)
    ]
    for date in date_range:
        beforeIsoFormat = date + "T00:00:00.000+09:00"
        afterIsoFormat = date + "T23:59:59.000+09:00"
        params = {
            "lastChangedFrom": beforeIsoFormat,
            "lastChangedTo": afterIsoFormat,
            "lastChangedType": types,
        }
        res = requests.get(url=url, headers=headers, params=params)
        res_data = res.json()
        if "data" not in res_data:
            return []
        result_data = res_data["data"]
        
        while True:
            data_list.extend(result_data["lastChangeStatuses"])
            if "more" in result_data and result_data["more"]:
                params["lastChangedFrom"] = result_data["more"]["moreFrom"]
                params["lastChangedTo"] = result_data["more"]["moreTo"]
                res = requests.get(url=url, headers=headers, params=params)
                res_data = res.json()
                if "data" in res_data:
                    result_data = res_data["data"]
                else:
                    break
            else:
                break
        # print(f"{date}건수: {len(result_data['lastChangeStatuses'])}")
    result = [item["productOrderId"] for item in data_list]
    print(f"[{date_from} ~ {date_to}] {types} 주문 건수: {len(result)}건")
    return [item["productOrderId"] for item in data_list]


def get_order_detail(token, product_order_ids: list):
    if not product_order_ids:
        return []
    batch_size = 300
    data_list = []
    headers = {"Authorization": token}
    url = "https://api.commerce.naver.com/external/v1/pay-order/seller/product-orders/query"
    for i in range(0, len(product_order_ids), batch_size):
        prod_order_id_batch = product_order_ids[i : i + batch_size]
        params = {"productOrderIds": prod_order_id_batch}
        res = requests.post(url=url, headers=headers, json=params)
        if res.status_code == 200:
            res_json = res.json()
            if "data" in res_json:
                data_list.extend(res_json["data"])
        else:
            print(f"Detail API Error: {res.status_code}")
    return data_list


# [추가] 발송 처리 API 함수
def dispatch_product_orders(token: str, dispatch_list: list) -> dict:
    url = "https://api.commerce.naver.com/external/v1/pay-order/seller/product-orders/dispatch"
    if not token.startswith("Bearer"):
        token = f"Bearer {token}"
    headers = {
        "Authorization": token,
        "Content-Type": "application/json",
    }
    payload = {"dispatchProductOrders": dispatch_list}
    try:
        res = requests.post(url, headers=headers, json=payload)
        return res.json()
    except Exception as e:
        return {"error": str(e)}


def dispatch_batch_api(token: str, data_batch: list) -> dict:
    url = "https://api.commerce.naver.com/external/v1/pay-order/seller/product-orders/dispatch"
    if not token.startswith("Bearer"):
        token = f"Bearer {token}"
    headers = {
        "Authorization": token,
        "Content-Type": "application/json",
        "Accept": "application/json;charset=UTF-8",
    }
    params = {"dispatchProductOrders": data_batch}
    try:
        res = requests.post(url, headers=headers, json=params)
        return res.json()
    except Exception as e:
        print(f"API Dispatch Error: {e}")
        return {"Dispatch Error": str(e)}
