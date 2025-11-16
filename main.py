import functions_framework
import os
import io
import datetime
import json
from google.cloud import storage
from google.cloud import secretmanager
from PIL import Image, ImageDraw, ImageFont
from flask import jsonify

# --- Configuration (Loaded from GCF Environment Variables) ---
BUCKET_NAME = os.environ.get("GCS_BUCKET_NAME", "").strip()
API_KEY = os.environ.get("API_KEY", "").strip()
SECRET_NAME = os.environ.get("SECRET_NAME", "").strip() 
PROJECT_ID = os.environ.get("PROJECT_ID", "").strip()


# --- Global Clients (Initialized once) ---
storage_client = None 
secret_client = secretmanager.SecretManagerServiceClient()

# --- Global Initialization (Executed on cold start) ---
def init_clients():
    """
    Loads the JSON key from Secret Manager and initializes the Storage Client.
    """
    global storage_client
    if storage_client:
        return # Already initialized

    try:
        if not SECRET_NAME or not PROJECT_ID:
            print("ERROR: Env Vars SECRET_NAME or PROJECT_ID are missing.")
            storage_client = "INITIALIZATION_FAILED"
            return
            
        secret_path = f"projects/{PROJECT_ID}/secrets/{SECRET_NAME}/versions/latest"
        
        print(f"INFO: Loading Secret '{secret_path}'...")
        response = secret_client.access_secret_version(request={"name": secret_path})
        key_json_string = response.payload.data.decode("UTF-8")
        
        key_data = json.loads(key_json_string)
        
        storage_client = storage.Client.from_service_account_info(key_data)
        print("INFO: Storage Client successfully initialized with private key.")

    except Exception as e:
        print(f"ERROR: Critical error during init_clients: {e}")
        storage_client = "INITIALIZATION_FAILED"

# Execute initialization when GCF loads (cold start)
init_clients()


@functions_framework.http
def add_text_to_image_service(request):
    """
    HTTP-triggered GCF.
    Accepts an image, text, and box coordinates,
    draws the text on the image, and saves the result as a PDF.
    """
    
    if storage_client == "INITIALIZATION_FAILED" or storage_client is None:
        print("ERROR: Call failed, Storage Client could not be initialized.")
        return jsonify({"error": "Server Error: Client initialization failed."}), 500

    # --- 1. Authentication ---
    if not API_KEY or not BUCKET_NAME:
        return jsonify({"error": "Server Configuration Error: Env Vars missing."}), 500
        
    key_from_header = request.headers.get("X-API-Key")
    if not key_from_header or key_from_header.strip() != API_KEY:
        return jsonify({"error": "Unauthorized."}), 401

    try:
        bucket = storage_client.bucket(BUCKET_NAME)
        if not bucket.exists():
             print(f"ERROR: Bucket '{BUCKET_NAME}' does not exist.")
             return jsonify({"error": "Server Configuration Error: Bucket not found."}), 500
    except Exception as e:
        return jsonify({"error": f"Server Configuration Error: {e}"}), 500

    # --- 2. Parse Request ---
    try:
        data = request.get_json(silent=True)
        if not data:
            return jsonify({"error": "Invalid JSON Request."}), 400

        source_image_path = data.get("source_image_path") # e.g., "templates/my-image.jpg"
        output_pdf_path = data.get("output_pdf_path") # e.g., "finished/my-new-image.pdf"
        text_to_add = data.get("text")
        box_coords = data.get("box_coords") # e.g., {"left": 100, "top": 100, "right": 300, "bottom": 200}
        
        # Optional: Font-Infos
        font_path = data.get("font_path", "fonts/DejaVuSans-Bold.ttf") # Default-Font
        initial_font_size = int(data.get("initial_font_size", 80))
        min_font_size = int(data.get("min_font_size", 20))
        text_color = tuple(data.get("text_color", (0, 0, 0))) # Default: Black

        if not all([source_image_path, output_pdf_path, text_to_add, box_coords]):
            return jsonify({"error": "Missing data: 'source_image_path', 'output_pdf_path', 'text', and 'box_coords' are required."}), 400
        
        # Extract box coordinates
        b = box_coords
        box_left = int(b["left"])
        box_top = int(b["top"])
        box_right = int(b["right"])
        box_bottom = int(b["bottom"])

    except Exception as e:
        return jsonify({"error": f"Invalid JSON Request: {e}"}), 400

    print(f"INFO: Starting image processing for: {source_image_path}")

    # --- 3. GCS Paths ---
    print(f"DEBUG: Looking for GCS Path (Image): gs://{BUCKET_NAME}/{source_image_path}")
    print(f"DEBUG: Looking for GCS Path (Font): gs://{BUCKET_NAME}/{font_path}")

    # --- 4. Load Image & Font from GCS ---
    try:
        blob_font = bucket.blob(font_path)
        blob_image = bucket.blob(source_image_path)

        font_data = blob_font.download_as_bytes()
        image_data = blob_image.download_as_bytes()
        
        img = Image.open(io.BytesIO(image_data)).convert("RGB")
        font_file = io.BytesIO(font_data)

    except Exception as e:
        print(f"ERROR: Error loading GCS blobs: {e}")
        return jsonify({"error": f"Could not find Image ({source_image_path}) or Font ({font_path})."}), 404

    # --- 5. Image Processing ---
    from pypdf import PdfWriter 
    
    draw = ImageDraw.Draw(img)

    # Calculate box dimensions from request data
    center_x = (box_left + box_right) // 2
    center_y = (box_top + box_bottom) // 2
    max_text_width = box_right - box_left - (int(data.get("padding_x", 40))) # 40px horizontal padding
    max_text_height = box_bottom - box_top - (int(data.get("padding_y", 20))) # 20px vertical padding

    final_font, final_size = get_font_size_for_text(
        text_to_add, font_file, max_text_width, max_text_height, initial_font_size, min_font_size
    )
    print(f"INFO: Using font size: {final_size}px for text: {text_to_add}")

    draw.text((center_x, center_y), text_to_add, font=final_font, fill=text_color, anchor="mm")

    # --- 6. Create PDF in memory and save to GCS ---
    try:
        pdf_writer = PdfWriter()
        
        img_pdf_io = io.BytesIO()
        img.save(img_pdf_io, format='PDF') # Save the edited image as PDF
        img_pdf_io.seek(0)
        pdf_writer.append(img_pdf_io)

        # Optional: A second page (e.g., T&Cs) could be added here
        # if data.get("back_image_path"):
        #    ... (Logic to load and append back page) ...

        final_pdf_io = io.BytesIO()
        pdf_writer.write(final_pdf_io)
        final_pdf_io.seek(0)

        # Use the output path specified by the user
        upload_blob = bucket.blob(output_pdf_path)
        upload_blob.upload_from_file(final_pdf_io, content_type='application/pdf')
        
        print(f"INFO: PDF successfully uploaded to gs://{BUCKET_NAME}/{output_pdf_path}.")

    except Exception as e:
        print(f"ERROR: Error creating or uploading PDF: {e}")
        return jsonify({"error": f"PDF creation failed: {e}"}), 500

    # --- 7. Create temporary Download-Link (Signed URL) ---
    try:
        signed_url = upload_blob.generate_signed_url(
            version="v4",
            expiration=datetime.timedelta(days=7),
            method="GET",
        )
    except Exception as e:
        print(f"ERROR: Error generating Signed URL: {e}")
        return jsonify({"error": f"Signed URL creation failed: {e}"}), 500

    # --- 8. Return Signed URL ---
    print(f"PDF successfully created and link generated for: {output_pdf_path}")
    print(f"DEBUG: Generated Signed URL: {signed_url}")
    
    return jsonify({"download_url": signed_url}), 200


# --- Helper Function---
def get_font_size_for_text(text, font_file_or_path, max_width, max_height, initial_size, min_size):
    """
    Calculates the largest possible font size for the text to fit in the given box.
    """
    current_size = initial_size
    font = None
    while current_size >= min_size:
        try:
            if isinstance(font_file_or_path, io.BytesIO):
                font_file_or_path.seek(0)
            font = ImageFont.truetype(font_file_or_path, current_size)
        except OSError:
            print(f"WARN: Font could not be loaded with size {current_size}.")
            current_size -= 5
            continue
        except Exception as e:
            print(f"ERROR: Critical Font Error: {e}. Using default font.")
            return ImageFont.load_default(), min_size
        text_bbox = font.getbbox(text)
        text_width = text_bbox[2] - text_bbox[0]
        text_height = text_bbox[3] - text_bbox[1]
        if text_width <= max_width and text_height <= max_height:
            return font, current_size
        current_size -= 1
        if current_size < min_size:
            print(f"WARN: Text '{text}' is too long, even with min size {min_size}px.")
            return font, min_size
    return ImageFont.load_default(), min_size