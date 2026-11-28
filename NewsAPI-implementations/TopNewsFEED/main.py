import os
import requests
from dotenv import load_dotenv


load_dotenv()
API_KEY = os.getenv("NEWS_API_KEY")

# Replacing links with readable word
def hyperlink(text, url):
    return f"\033]8;;{url}\033\\{text}\033]8;;\033\\"



url = "https://newsapi.org/v2/everything"
top_headlines = "https://newsapi.org/v2/top-headlines"


params = {
    "q": "General",
    "language": "en",
    "sortBy": "relevancy",
    # "from": "2026-11-25", # for filtering 
    # "to": "2026-11-26"
    "pageSize": 3
}

headline_params = {
    "country":"us",
    "category" : "general",
    "pageSize" : 2
    
}
# newsapi prefers header based authentication
headers = {
    "X-Api-Key": API_KEY
}

response = requests.get(
    url,
    params=params,
    headers=headers,
    timeout=15
)


top_headlines_req = requests.get(
    top_headlines,
    params=headline_params,
    headers=headers,
    timeout=10
)

# Converts Json into python data 
data = response.json()

articles = data["articles"]

# TOP HEADLINES JSON TO PYTHON DATA
data_th = top_headlines_req.json()
articles_th = data_th["articles"]


for article in articles:
    url  = article["url"]
    print("Title:", article["title"])
    print("Source:", article["source"]["name"])
    print("Description:", article["description"], )
    print("URL:",hyperlink("LINK", url))
    print("Published At: ", article["publishedAt"])
    print("-" * 50)

print("=="*40)

for article in articles_th:
    url  = article["url"]
    print("Title:", article["title"]) 
    print("Source:", article["source"]["name"])
    print("Description:", article["description"], )
    print("URL:",hyperlink("LINK", url))
    print("Published At: ", article["publishedAt"])
    print("-" * 50)

