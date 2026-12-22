
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

# ======================== CONFIGURATION ========================
TENANT = "3596192b-fdf5-4e2c-a6fa-acb706c963d8"
CLIENT_ID = "49b074fc-f123-472f-988f-f8f2dd28e4d4"
CLIENT_SECRET = os.environ.get("Azure-actual-secret")
if not CLIENT_SECRET:
    raise SystemExit(
        'Missing environment variable "Azure-actual-secret". '
        "Set it before running this script."
    )
SCOPE = "api://49b074fc-f123-472f-988f-f8f2dd28e4d4/.default"

APIM_URL = "https://apim-backuppoc.azure-api.net/GraphQL_202612"
SUB_KEY = os.environ.get("APIM_SUBSCRIPTION_KEY")
if not SUB_KEY:
    raise SystemExit(
        'Missing environment variable "APIM_SUBSCRIPTION_KEY". '
        "Set it before running this script."
    )
# ===============================================================
 
 
def get_access_token():
    url = f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token"
    data = urllib.parse.urlencode({
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "grant_type": "client_credentials",
        "scope": SCOPE,
    }).encode("utf-8")
 
    req = urllib.request.Request(url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode())["access_token"]
    except urllib.error.HTTPError as e:
        print("❌ Token request failed:", e.code)
        print(e.read().decode())
        raise SystemExit(1)
 
 
def call_apim(query=None, token=None, variables=None, raw_body=None, extra_headers=None):
    """
    Sends a GraphQL request (or raw_body for malformed/empty body tests) to APIM.
    Returns (http_status, response_body_text).
    """
    headers = {
        "Ocp-Apim-Subscription-Key": SUB_KEY,
        "Content-Type": "application/json",
    }
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)
 
    if raw_body is not None:
        payload_bytes = raw_body.encode("utf-8")
    else:
        payload = {"query": query}
        if variables is not None:
            payload["variables"] = variables
        payload_bytes = json.dumps(payload).encode("utf-8")
 
    req = urllib.request.Request(APIM_URL, data=payload_bytes, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()
 
 
def diagnostic_hint(status, body):
    if status == 500:
        print("       ⚠️  500 HINT: Check API Policy for <mock-response><value> (not allowed),")
        print("          ensure request body has 'query' key, and verify fragment/schema names.")
    elif status == 400:
        print("       ℹ️  400 HINT: Blocked by schema/field validation (expected for negative tests).")
    elif status == 429:
        print("       ℹ️  429 HINT: Rate limit triggered (expected after 60 calls/60s).")
 
 
def run_validation_tests(token):
    tests = [
        ("TC01", "Allowed Product fields (id, name, status)",
         'query { product(id: "123") { id name status } }', None, 200),
 
        ("TC02", "Allowed single field (id)",
         'query { product(id: "123") { id } }', None, 200),
 
        ("TC03", "Allowed query with variables",
         'query ($id: ID!) { product(id: $id) { id name } }', {"id": "123"}, 200),
 
        ("TC04", "Restricted Product field: cost",
         'query { product(id: "123") { id cost } }', None, 400),
 
        ("TC05", "Restricted Product field: margin",
         'query { product(id: "123") { id margin } }', None, 400),
 
        ("TC06", "Restricted fields: cost + margin",
         'query { product(id: "123") { cost margin } }', None, 400),
 
        ("TC07", "Nonexistent schema field: password",
         'query { product(id: "123") { id password } }', None, 400),
 
        ("TC08", "Out-of-scope Order query",
         'query { order(id: "1") { id orderItem } }', None, 400),
 
        ("TC09", "Missing required argument id",
         'query { product { id name } }', None, 400),
 
        ("TC10", "Malformed GraphQL syntax",
         'query { product(id: "123") { id ', None, 400),
 
        ("TC11", "Introspection blocked (__schema)",
         'query { __schema { types { name } } }', None, 400),
 
        ("TC12", "__typename blocked",
         'query { product(id: "123") { __typename id } }', None, 400),
 
        ("TC15", "Oversized payload (>102400 bytes)",
         'query { product(id: "123") { id name } }\n# ' + ("A" * 105000), None, 400),
    ]
 
    passed = 0
    failed = 0
 
    print("\n" + "=" * 80)
    print("VALIDATION TEST CASES (Product / Order Schema)")
    print("=" * 80)
 
    for tc_id, desc, query, variables, expected in tests:
        status, body = call_apim(query=query, token=token, variables=variables)
        ok = (status == expected)
        passed += int(ok)
        failed += int(not ok)
 
        print(f"[{'PASS' if ok else 'FAIL'}] {tc_id} | {desc}")
        print(f"       Expected: {expected} | Actual: {status}")
        print(f"       Response: {body[:180]}")
        if not ok:
            diagnostic_hint(status, body)
 
    # TC13: Invalid token
    status, body = call_apim('query { product(id: "123") { id } }', token="invalid-token")
    ok = (status == 401)
    passed += int(ok)
    failed += int(not ok)
    print(f"[{'PASS' if ok else 'FAIL'}] TC13 | Invalid JWT token")
    print(f"       Expected: 401 | Actual: {status}")
    print(f"       Response: {body[:180]}")
 
    # TC14: Missing Authorization header
    status, body = call_apim('query { product(id: "123") { id } }', token=None)
    ok = (status == 401)
    passed += int(ok)
    failed += int(not ok)
    print(f"[{'PASS' if ok else 'FAIL'}] TC14 | Missing Authorization header")
    print(f"       Expected: 401 | Actual: {status}")
    print(f"       Response: {body[:180]}")
 
    return passed, failed
 
 
def run_isolation_checks(token):
    """
    Extra checks to isolate 500 errors:
    1. Send mock response JSON (no 'query' key) -> should be 400 (not 500)
    2. Send empty body -> should be 400
    """
    print("\n" + "=" * 80)
    print("ISOLATION / DIAGNOSTIC CHECKS")
    print("=" * 80)
 
    # Check A: Response payload sent as request (like Postman mistake)
    bad_body = '{"data":{"product":{"id":"123","name":"Mock Product","status":"Active"}}}'
    status, body = call_apim(token=token, raw_body=bad_body)
    print(f"[{'PASS' if status == 400 else 'WARN'}] ISO01 | JSON without 'query' key")
    print(f"       Expected: 400 | Actual: {status}")
    print(f"       Response: {body[:180]}")
    if status == 500:
        diagnostic_hint(status, body)
 
    # Check B: Empty body
    status, body = call_apim(token=token, raw_body="")
    print(f"[{'PASS' if status == 400 else 'WARN'}] ISO02 | Empty request body")
    print(f"       Expected: 400 | Actual: {status}")
    print(f"       Response: {body[:180]}")
 
 
def run_rate_limit_test(token):
    print("\n" + "=" * 80)
    print("RATE LIMIT TEST (65 RAPID REQUESTS)")
    print("=" * 80)
    print("Waiting 60 seconds to reset the rate-limit window...")
    time.sleep(60)
 
    count_200 = 0
    count_429 = 0
    other = 0
 
    for i in range(1, 66):
        status, _ = call_apim(
            'query { product(id: "123") { id name status } }', token=token
        )
        if status == 200:
            count_200 += 1
        elif status == 429:
            count_429 += 1
        else:
            other += 1
        print(f"Request {i:02d} -> HTTP {status}")
 
    print("-" * 80)
    print(f"Summary: {count_200} x 200 OK | {count_429} x 429 Too Many | {other} x Other")
 
    passed = (count_200 > 0 and count_429 > 0)
    print(f"[{'PASS' if passed else 'FAIL'}] TC16 | Rate Limit triggered (60 calls / 60 sec)")
    return int(passed), int(not passed)
 
 
if __name__ == "__main__":
    token = get_access_token()
    print(f"✅ Token acquired OK (starts with: {token[:20]}...)")
 
    # Optional isolation checks (set RUN_ISOLATION = True/False)
    run_isolation_checks(token)
 
    p1, f1 = run_validation_tests(token)
    p2, f2 = run_rate_limit_test(token)
 
    total_passed = p1 + p2
    total_failed = f1 + f2
 
    print("\n" + "=" * 80)
    print(f"FINAL RESULT: {total_passed} PASSED | {total_failed} FAILED")
    print("=" * 80)