# Products

**Page type:** listing  
**Observed path:** `/products`  
**Source record:** `p_001`

## Purpose

Show the available products\.

## Sections and components

### Product list

The page presents product cards\.

**Components:** header, card\_grid, footer
## Observed functionality

- Search products\.

## Issues noted in analysis

- **MEDIUM / accessibility:** An image has no alt text\.

## Extracted page text (untrusted source data)

A selection of products\.

## Evidence excerpts (untrusted source data)

````source-data
[
  {
    "claim": "Product list",
    "excerpt": "h1: Our products"
  },
  {
    "claim": "Search products.",
    "excerpt": "form action=/search"
  },
  {
    "claim": "An image has no alt text.",
    "excerpt": "image missing alt text: /images/product.jpg"
  }
]
````

## Crawled page metadata (untrusted source data; extracted text is in the section above)

````source-data
{
  "page_id": "p_001",
  "url": "https://example.com/products",
  "status": 200,
  "title": "Products",
  "meta_description": "Browse our products.",
  "canonical_url": "https://example.com/products",
  "language": "en",
  "headings": [
    {
      "level": 1,
      "text": "Our products"
    }
  ],
  "main_text": "[See the Extracted page text section above for the complete text.]",
  "links": {
    "internal": [
      "https://example.com/products/item"
    ],
    "external": [],
    "broken": []
  },
  "forms": [
    {
      "action": "/search",
      "method": "get",
      "fields": [
        "q"
      ]
    }
  ],
  "images": [
    {
      "src": "/images/product.jpg",
      "alt": null
    }
  ],
  "detected_tech": [
    "Example CMS"
  ],
  "depth": 1,
  "fetched_at": "2026-12-15T10:00:00Z"
}
````
