import reflex as rx
import os

api_url = os.getenv("API_URL", "http://localhost:8000")
config = rx.Config(
    app_name="order_packing_page",
    plugins=[
        rx.plugins.SitemapPlugin(),
        rx.plugins.TailwindV4Plugin(),
    ],
    api_url=api_url,
    cors_allowed_origins=["*"]
)
