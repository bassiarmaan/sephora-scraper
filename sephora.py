import requests
import json
import time
import re

print("=" * 80)
print("SEPHORA CONCEALER SCRAPER (API VERSION)")
print("=" * 80)

print("\n[STEP 1] Establishing session with Sephora...")
print("=" * 80)

search_page_url = "https://www.sephora.com/search?keyword=concealer"
session = requests.Session()

initial_headers = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:144.0) Gecko/20100101 Firefox/144.0',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.5',
    'Connection': 'keep-alive',
}

print(f"Visiting: {search_page_url}")
page_response = session.get(search_page_url, headers=initial_headers, timeout=10)
print(f"Status: {page_response.status_code}")
print(f"✓ Session established with {len(session.cookies)} cookies")

print("\n[STEP 2] Fetching product data from search API...")
print("=" * 80)

api_base_url = "https://www.sephora.com/api/v2/catalog/search/"
search_keyword = "concealer"

params = {
    'type': 'keyword',
    'q': search_keyword,
    'page': 60, 
    'currentPage': 1,
    'loc': 'en-US',
    'ch': 'rwd',
    'countryCode': 'US',
    'includeEDD': 'true',
    'content': 'true',
    'includeRegionsMap': 'true',
}

api_headers = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:144.0) Gecko/20100101 Firefox/144.0',
    'Accept': '*/*',
    'Accept-Language': 'en-US,en;q=0.5',
    'x-requested-source': 'rwd',
    'Referer': search_page_url,
    'Connection': 'keep-alive',
}

# Helper to fetch all shades/SKUs for a given product using PDP API
def fetch_product_shades(product_id: str, product_obj: dict, sess: requests.Session, referer: str) -> list:
    """
    Returns a list of shade dicts for the given Sephora productId.

    Attempts multiple known response shapes. Each shade dict includes at least
    skuId, name/label when available, and color (hex or descriptive) if present.
    """
    # Prefer PDP HTML as referer when available
    html_referer = referer
    try:
        if isinstance(product_obj, dict) and 'targetUrl' in product_obj and isinstance(product_obj['targetUrl'], str):
            html_referer = f"https://www.sephora.com{product_obj['targetUrl']}"
    except Exception:
        pass

    pdp_headers = {
        'User-Agent': api_headers['User-Agent'],
        'Accept': 'application/json, text/plain, */*',
        'Accept-Language': api_headers['Accept-Language'],
        'x-requested-source': api_headers['x-requested-source'],
        'X-Requested-With': 'XMLHttpRequest',
        'Referer': html_referer,
        'Connection': 'keep-alive',
    }

    # Prefer the PDP URL provided by search API (most reliable)
    candidate_urls = []
    if isinstance(product_obj, dict):
        if 'url' in product_obj and isinstance(product_obj['url'], str):
            candidate_urls.append(product_obj['url'])
        # Construct fallback using currentSku skuId
        prefered_sku = None
        current_sku = product_obj.get('currentSku') if isinstance(product_obj.get('currentSku'), dict) else None
        if current_sku and 'skuId' in current_sku:
            prefered_sku = current_sku['skuId']
        if prefered_sku:
            candidate_urls.append(f"https://www.sephora.com/api/catalog/products/{product_id}?preferedSku={prefered_sku}")

    # Additional fallbacks
    candidate_urls.extend([
        f"https://www.sephora.com/api/catalog/products/{product_id}",
        f"https://www.sephora.com/api/users/profiles/current/product/{product_id}",
        f"https://www.sephora.com/api/v2/catalog/products/{product_id}",
    ])

    last_error = None
    for url in candidate_urls:
        try:
            resp = sess.get(url, headers=pdp_headers, timeout=15)
        except requests.exceptions.RequestException as e:
            last_error = e
            continue

        if resp.status_code != 200:
            # Try next candidate
            try:
                # Save first failure body for debugging of at least one product
                debug_name = f"pdp_{product_id}_status{resp.status_code}.txt"
                with open(debug_name, 'w', encoding='utf-8') as df:
                    df.write(resp.text[:2000])
            except Exception:
                pass
            continue

        try:
            pdp = resp.json()
        except json.JSONDecodeError as e:
            last_error = e
            continue

        # Recursively find all dicts that look like SKUs
        def iter_dicts(node):
            if isinstance(node, dict):
                yield node
                for v in node.values():
                    yield from iter_dicts(v)
            elif isinstance(node, list):
                for v in node:
                    yield from iter_dicts(v)

        raw_skus = []
        for obj in iter_dicts(pdp):
            # Heuristic: looks like a SKU if it has a skuId and some descriptive fields
            if 'skuId' in obj or ('id' in obj and str(obj.get('id', '')).isdigit()):
                # Avoid collecting the entire product dict: require some SKU-ish attribute
                if any(k in obj for k in ['displayName', 'label', 'skuName', 'colorCode', 'imageUrl', 'primaryImage']):
                    raw_skus.append(obj)

        # Deduplicate by skuId
        seen = set()
        shades = []
        for sku in raw_skus:
            sku_id = str(sku.get('skuId') or sku.get('id') or '')
            if not sku_id or sku_id in seen:
                continue
            seen.add(sku_id)
            shade = {'skuId': sku_id}
            # Swatch image URL constructed from skuId
            shade['swatchImage'] = f"https://www.sephora.com/productimages/sku/s{sku_id}+sw.jpg"
            # Names/labels
            for key in ['displayName', 'skuName', 'label', 'name', 'shadeName', 'variationValue']:
                if key in sku and sku[key]:
                    shade['name'] = str(sku[key])
                    break
            # Colors
            for key in ['colorCode', 'color', 'hexColor', 'rgb']:
                if key in sku and sku[key]:
                    shade['color'] = sku[key]
                    break
            # Images (best effort)
            for key in ['imageUrl', 'skuImageUrl', 'primaryImage', 'image']:
                if key in sku and sku[key]:
                    shade['image'] = sku[key]
                    break
            shades.append(shade)

        if shades:
            # Save one example PDP JSON for verification per product
            try:
                with open(f"pdp_{product_id}.json", 'w', encoding='utf-8') as outf:
                    json.dump(pdp, outf, indent=2)
            except Exception:
                pass
            return shades

    # Final fallback: scrape PDP HTML swatch buttons
    try:
        if isinstance(product_obj, dict) and isinstance(product_obj.get('targetUrl'), str):
            html_url = f"https://www.sephora.com{product_obj['targetUrl']}"
            html_headers = {
                'User-Agent': api_headers['User-Agent'],
                'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
                'Accept-Language': api_headers['Accept-Language'],
                'Connection': 'keep-alive',
                'Referer': referer,
            }
            html_resp = sess.get(html_url, headers=html_headers, timeout=15)
            if html_resp.status_code == 200:
                html = html_resp.text
                # Find swatch buttons; capture aria-label and nearby sku image URL
                shades = []
                # Roughly split by button to scope nearby image
                for section in re.split(r'<button', html):
                    if 'data-at="swatch"' not in section:
                        continue
                    # Shade name
                    m_name = re.search(r'aria-label\s*=\s*"([^"]+)"', section)
                    shade_name = m_name.group(1) if m_name else None
                    # SKU id from image url if present
                    m_img = re.search(r'/productimages/sku/s(\d+)[^\"]*', section)
                    sku_id = m_img.group(1) if m_img else None
                    # Color code if embedded
                    m_color = re.search(r'data-color(?:-code)?\s*=\s*"([^"]+)"', section)
                    color = m_color.group(1) if m_color else None
                    if shade_name or sku_id:
                        shade = {}
                        if sku_id:
                            shade['skuId'] = sku_id
                            shade['image'] = f"https://www.sephora.com/productimages/sku/s{sku_id}-main-zoom.jpg"
                            shade['swatchImage'] = f"https://www.sephora.com/productimages/sku/s{sku_id}+sw.jpg"
                        if shade_name:
                            shade['name'] = shade_name
                        if color:
                            shade['color'] = color
                        shades.append(shade)
                # Deduplicate by skuId/name
                deduped = []
                seen = set()
                for s in shades:
                    key = (s.get('skuId'), s.get('name'))
                    if key in seen:
                        continue
                    seen.add(key)
                    deduped.append(s)
                if deduped:
                    try:
                        with open(f"pdp_{product_id}_html_sample.txt", 'w', encoding='utf-8') as hf:
                            hf.write(html[:4000])
                    except Exception:
                        pass
                    return deduped
    except Exception as e:
        try:
            with open(f"pdp_{product_id}_html_error.txt", 'w', encoding='utf-8') as ef:
                ef.write(str(e))
        except Exception:
            pass

    # Fall back to empty on failure
    return []



print(f"API Endpoint: {api_base_url}")
print(f"Search Keyword: '{search_keyword}'")
print(f"Results per page: {params['page']}")
print("\nSending HTTP GET request to API...")

try:
    response = session.get(api_base_url, params=params, headers=api_headers, timeout=10)

    print(f"\n[RESPONSE RECEIVED]")
    print(f"Status Code: {response.status_code} ({response.reason})")
    print(f"Content-Type: {response.headers.get('Content-Type', 'Not specified')}")
    print(f"Content-Length: {len(response.content)} bytes")
    print(f"Response Time: {response.elapsed.total_seconds():.2f} seconds")

except requests.exceptions.Timeout:
    print("\n[ERROR] Request timed out after 10 seconds")
    exit(1)
except requests.exceptions.RequestException as e:
    print(f"\n[ERROR] Request failed: {str(e)}")
    exit(1)

if response.status_code == 200:
    print("\n" + "=" * 80)
    print("[PARSING JSON RESPONSE]")
    print("=" * 80)

    try:
        data = response.json()
        print("✓ Successfully parsed JSON response")

        with open('sephora_api_response.json', 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
        print(f"✓ Saved raw API response to 'sephora_api_response.json'")

        print(f"\nTop-level keys in response: {list(data.keys())}")

        products = []

        # Paginate through all pages to gather all products
        all_products = []
        page_index = 1
        max_pages = 50
        while page_index <= max_pages:
            params['currentPage'] = page_index
            try:
                page_resp = session.get(api_base_url, params=params, headers=api_headers, timeout=10)
            except requests.exceptions.RequestException:
                break
            if page_resp.status_code != 200:
                break
            try:
                page_data = page_resp.json()
            except json.JSONDecodeError:
                break

            if 'products' in page_data and isinstance(page_data['products'], list):
                page_products = page_data['products']
            elif 'data' in page_data and isinstance(page_data['data'], dict) and 'products' in page_data['data'] and isinstance(page_data['data']['products'], list):
                page_products = page_data['data']['products']
            elif 'results' in page_data and isinstance(page_data['results'], list):
                page_products = page_data['results']
            else:
                page_products = []

            print(f"Collected page {page_index} with {len(page_products)} products")
            if not page_products:
                break
            all_products.extend(page_products)
            # Stop if fewer than requested per-page, probably last page
            if len(page_products) < int(params.get('page', 60)):
                break
            page_index += 1
            time.sleep(0.2)

        products_data = all_products
        if not products_data:
            # fall back to current response single page if pagination yielded nothing
            if 'products' in data:
                products_data = data['products']
            elif 'data' in data and isinstance(data['data'], dict) and 'products' in data['data']:
                products_data = data['data']['products']
            elif 'results' in data:
                products_data = data['results']
            else:
                products_data = []
                print("\n⚠ Could not find products array in expected locations")
                print(f"Response structure: {json.dumps(data, indent=2)[:500]}...")

        if products_data:
            print("\n" + "=" * 80)
            print("[EXTRACTING PRODUCT DATA INCLUDING IMAGES]")
            print("=" * 80)

            for idx, item in enumerate(products_data, 1):  
                print(f"\n--- Processing Product {idx}/{len(products_data)} ---")
                
                if not isinstance(item, dict):
                    continue
                
                # Extract required fields
                product = {}
                
                # Product name
                product['productName'] = item.get('productName') or item.get('displayName') or ''
                
                # Product ID
                product['productId'] = item.get('productId') or ''
                
                # Brand
                product['brandName'] = item.get('brandName') or item.get('brand') or ''

                # Rating
                product['rating'] = item.get('rating') or ''
                
                # Price
                price = item.get('listPrice') or item.get('price') or ''
                if item.get('currentSku') and isinstance(item['currentSku'], dict):
                    sku_price = item['currentSku'].get('listPrice') or item['currentSku'].get('salePrice')
                    if sku_price:
                        price = sku_price
                product['price'] = price
                
                # URL
                if item.get('targetUrl'):
                    product['url'] = f"https://www.sephora.com{item['targetUrl']}"
                elif item.get('productUrl'):
                    product['url'] = item['productUrl']
                else:
                    product['url'] = ''
                
                # Image (prefer heroImage, fallback to image450 or image250)
                product['image'] = (
                    item.get('heroImage') or
                    item.get('image450') or
                    item.get('image250') or
                    item.get('image135') or
                    ''
                )
                
                # Fetch shades
                product_id = product['productId']
                shades = []
                if product_id:
                    shades = fetch_product_shades(product_id, item, session, referer=search_page_url)
                    print(f"  ✓ Found {len(shades)} shades for product {product_id}")
                    time.sleep(0.2)
                else:
                    print("  ⚠ No productId found; skipping shade fetch")
                
                # Format shades: {skuId, name, swatchImage}
                product['shades'] = []
                for shade in shades:
                    shade_obj = {
                        'skuId': shade.get('skuId', ''),
                        'name': shade.get('name', ''),
                        'swatchImage': shade.get('swatchImage', ''),
                    }
                    product['shades'].append(shade_obj)
                
                products.append(product)

            print(f"\n✓ Extracted {len(products)} products with image data")

    except json.JSONDecodeError as e:
        print(f"✗ Failed to parse JSON: {str(e)}")
        print(f"Response text (first 500 chars): {response.text[:500]}")
        products = []

    print("\n" + "=" * 80)
    print("[RESULTS SUMMARY]")
    print("=" * 80)

    if products:
        print(f"\n✓ Successfully extracted {len(products)} products!\n")
        print("=" * 80)
        
        # Save the structured JSON output
        try:
            with open('concealer_products.json', 'w', encoding='utf-8') as outf:
                json.dump(products, outf, indent=2)
            print(f"\n💾 Saved {len(products)} products to 'concealer_products.json'")
            
            # Print summary
            total_shades = sum(len(p.get('shades', [])) for p in products)
            print(f"   Total shades collected: {total_shades}")
            for idx, product in enumerate(products, 1):
                print(f"\n   Product {idx}: {product.get('productName', 'Unknown')}")
                print(f"      ID: {product.get('productId')}")
                print(f"      Rating: {product.get('rating')}")
                print(f"      Price: {product.get('price')}")
                print(f"      Shades: {len(product.get('shades', []))}")
        except Exception as e:
            print(f"\n✗ Failed to save products: {e}")

        print("\n💡 Check 'sephora_api_response.json' for the complete API response")
    else:
        print("\n⚠ [WARNING] No products found!")
        print("Possible reasons:")
        print("  - API response structure may have changed")
        print("  - API authentication failed")
        print("  - Rate limiting active")
        print("  - Incorrect request payload")
        print("\n💡 Check 'sephora_api_response.json' to see the actual API response")
else:
    print("\n" + "=" * 80)
    print("[ERROR] API REQUEST FAILED")
    print("=" * 80)
    print(f"Status Code: {response.status_code} ({response.reason})")
    print(f"API Endpoint: {response.url}")

    try:
        error_data = response.json()
        print(f"\nError Response:")
        print(json.dumps(error_data, indent=2))
    except:
        print(f"\nResponse Text (first 500 chars):")
        print(response.text[:500])

    print(f"\nResponse Headers:")
    for key, value in response.headers.items():
        print(f"  {key}: {value}")

    print("\nPossible reasons:")
    print("  - API key is invalid or expired")
    print("  - Missing required headers (seph-access-token)")
    print("  - Rate limiting active")
    print("  - API endpoint has changed")
    print("  - CORS or authentication issues")
    print("=" * 80)
