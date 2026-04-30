"""Quick test — run this to check if Groq API is working."""
import os
from dotenv import load_dotenv
from groq import Groq

load_dotenv()

key = os.getenv("GROQ_API_KEY")
print(f"API key loaded: {'YES (' + key[:8] + '...)' if key else 'NO — .env not found!'}")

if not key:
    print("Fix: Make sure .env file exists with GROQ_API_KEY=your_key")
    print("Get a free key at: https://console.groq.com")
    exit()

client = Groq(api_key=key)

try:
    response = client.chat.completions.create(
        model="llama-3.1-8b-instant",
        messages=[{"role": "user", "content": "Say 'Groq is working!' and nothing else."}],
        max_tokens=20,
    )
    print(f"Groq response: {response.choices[0].message.content.strip()}")
    print("\n✅ Groq is working! Run main.py now.")
except Exception as e:
    print(f"\n❌ Groq error: {e}")
