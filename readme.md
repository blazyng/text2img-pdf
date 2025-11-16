# Google Cloud Function: PDF & Image Text-Adder Service

### Note

This is the generalized and "cleaned" version of a Cloud Function originally developed for a private project (connecting to Shopify Flow). It has been stripped of specific business logic and rebuilt as a flexible web service.

## Overview

This is a Python-based Google Cloud Function (2nd Gen) workflow that serves as a generic web service to dynamically draw text onto images and return the result as a PDF.

The project is designed as a server-to-server service that can be called by any backend (e.g., an e-commerce webhook, CMS, or app).

## Workflow

1. **Trigger:** An external service sends a `POST` request with a JSON payload to the Cloud Function's HTTP URL.
    
2. **Security:** The request must send an `X-API-Key` in the header, which is validated in the GCF.
    
3. **Processing (GCF):**
    
    - The GCF reads the JSON payload to determine the path to the source image (`source_image_path`), the text to be drawn (`text`), and the target coordinates (`box_coords`).
        
    - It loads the source image and the requested font from a Google Cloud Storage (GCS) Bucket.
        
    - It uses `Pillow` (PIL) to dynamically and centrally draw the text onto the image.
        
    - The font size is automatically scaled (`get_font_size_for_text`) based on the length of the text and the size of the `box_coords`.
        
    - `pypdf` converts the edited image into a single-page PDF file.
        
4. **Storage (GCS):** The finished PDF file is uploaded to the GCS bucket at the `output_pdf_path` specified in the JSON payload.
    
5. **Signing (Secret Manager):** The GCF uses a private JSON key (stored securely in **Secret Manager**) to generate a 7-day valid `v4 Signed URL` for the PDF file.
    
6. **Response:** The GCF sends the `Signed URL` as a JSON response to the caller.
    

## Technology Stack

- Google Cloud Functions (2nd Gen, Python 3.12)
    
- Google Cloud Storage (GCS)
    
- Google Secret Manager
    
- Google Cloud Build (for CI/CD)
    
- Python Libraries: `functions-framework`, `google-cloud-storage`, `google-cloud-secret-manager`, `Pillow`, `pypdf`
    

## Example API Call (JSON-Body)

A `POST` request to the GCF-URL with the following JSON body:

JSON

```
{
    "source_image_path": "templates/my-certificate.jpg",
    "output_pdf_path": "finished-certificates/user_123_certificate.pdf",
    "text": "Max Mustermann",
    "box_coords": {
      "left": 328,
      "top": 766,
      "right": 964,
      "bottom": 870
    },
    "font_path": "fonts/My-Font.ttf",
    "initial_font_size": 100,
    "text_color": [0, 0, 0]
}
```