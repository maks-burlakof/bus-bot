def atlas_order_url(atlas_base_url: str, atlas_order_id: str) -> str:
    return f"{atlas_base_url.rstrip('/')}/order/{atlas_order_id}"
