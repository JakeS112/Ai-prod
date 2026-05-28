# ============================================================
# app.py — Study Guide Generator Backend (Flask + Claude API)
# ============================================================
# This is the "brain" of our app. It:
#   1. Receives uploaded files or pasted text from the browser
#   2. Extracts text from PDFs, DOCX, or TXT files
#   3. Sends that text to the Claude AI API
#   4. Returns a structured study guide as JSON
# ============================================================

import os
import json
import anthropic

from flask import Flask, request, jsonify, render_template, send_from_directory
from flask_cors import CORS
from dotenv import load_dotenv
from werkzeug.utils import secure_filename

# --- File-reading libraries ---
import PyPDF2          # Reads PDF files
import docx            # Reads DOCX (Word) files

# Load environment variables from .env file (where your API key lives)
load_dotenv()

# ── App Setup ──────────────────────────────────────────────
app = Flask(__name__, template_folder="templates", static_folder="static")
CORS(app)  # Allow the frontend (browser) to talk to this backend

# Folder where uploaded files will be saved temporarily
UPLOAD_FOLDER = "uploads"
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# Only allow these file types for uploads
ALLOWED_EXTENSIONS = {"pdf", "docx", "txt"}

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB max upload size

# ── Helper: Check File Extension ───────────────────────────
def allowed_file(filename):
    """Returns True if the file has an allowed extension (pdf, docx, txt)."""
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


# ── Helper: Extract Text from File ─────────────────────────
def extract_text_from_file(filepath, filename):
    """
    Reads a file and returns its text content as a string.
    Handles PDF, DOCX, and TXT formats.
    """
    ext = filename.rsplit(".", 1)[1].lower()  # Get file extension

    if ext == "txt":
        # Plain text — just open and read it
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()

    elif ext == "pdf":
        # PDF — use PyPDF2 to read each page
        text = ""
        with open(filepath, "rb") as f:
            reader = PyPDF2.PdfReader(f)
            for page in reader.pages:
                page_text = page.extract_text()
                if page_text:
                    text += page_text + "\n"
        return text

    elif ext == "docx":
        # Word document — use python-docx to read paragraphs
        doc = docx.Document(filepath)
        text = "\n".join([para.text for para in doc.paragraphs if para.text.strip()])
        return text

    return ""  # Unknown type — return empty string


# ── Helper: Build the AI Prompt ────────────────────────────
def build_prompt(text):
    """
    Creates the instruction we send to Claude.
    We ask Claude to return JSON so our JavaScript can easily parse it.
    The prompt is very specific about the format we want.
    """
    prompt = f"""You are an expert study guide creator and educator.

Analyze the following text and create a comprehensive study guide. 
Return ONLY valid JSON with NO extra text, no markdown code blocks, no explanation.

The JSON must follow this exact structure:
{{
  "summary": "A clear 3-5 paragraph summary of the main content",
  "key_terms": [
    {{"term": "Term Name", "definition": "Clear definition of this term"}},
    {{"term": "Term Name", "definition": "Clear definition of this term"}}
  ],
  "important_concepts": [
    {{"concept": "Concept Title", "explanation": "Detailed explanation of this concept"}},
    {{"concept": "Concept Title", "explanation": "Detailed explanation of this concept"}}
  ],
  "flashcards": [
    {{"front": "Question or term on front of card", "back": "Answer or definition on back"}},
    {{"front": "Question or term on front of card", "back": "Answer or definition on back"}}
  ],
  "quiz": [
    {{
      "question": "Multiple choice question text?",
      "options": ["Option A", "Option B", "Option C", "Option D"],
      "correct": 0,
      "explanation": "Why this answer is correct"
    }}
  ]
}}

Rules:
- Generate at least 8 key terms
- Generate at least 5 important concepts  
- Generate at least 10 flashcards
- Generate exactly 8 quiz questions
- Quiz "correct" field is the INDEX (0, 1, 2, or 3) of the correct option
- Make quiz questions genuinely challenging but fair
- Keep all content accurate to the source material

Here is the text to analyze:

{text[:12000]}
"""
    return prompt


# ── Route: Serve the Homepage ───────────────────────────────
@app.route("/")
def index():
    """Serves the main HTML page."""
    return render_template("index.html")


# ── Route: Generate Study Guide ─────────────────────────────
@app.route("/generate", methods=["POST"])
def generate():
    """
    Main endpoint. Receives text (pasted or from a file),
    calls Claude API, and returns the study guide as JSON.
    """
    text = ""
    filename_used = ""

    # ── Case 1: User uploaded a file ──
    if "file" in request.files and request.files["file"].filename != "":
        file = request.files["file"]

        if not allowed_file(file.filename):
            return jsonify({"error": "File type not supported. Please upload PDF, DOCX, or TXT."}), 400

        # Save file safely (prevents path-traversal attacks)
        filename = secure_filename(file.filename)
        filepath = os.path.join(app.config["UPLOAD_FOLDER"], filename)
        file.save(filepath)
        filename_used = filename

        # Extract text from the file
        text = extract_text_from_file(filepath, filename)

        # Clean up: delete the file after reading it
        os.remove(filepath)

    # ── Case 2: User pasted text ──
    elif "text" in request.form and request.form["text"].strip():
        text = request.form["text"].strip()

    else:
        return jsonify({"error": "Please provide a file or paste some text."}), 400

    # Make sure we actually got some text
    if not text or len(text.strip()) < 50:
        return jsonify({"error": "Not enough text to generate a study guide. Please provide more content."}), 400

    # ── Call Claude API ──
    try:
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            return jsonify({"error": "API key not found. Please check your .env file."}), 500

        # Create the Anthropic client
        client = anthropic.Anthropic(api_key=api_key)

        # Send our prompt to Claude
        message = client.messages.create(
            model="claude-sonnet-4-5",         # Use Claude Sonnet
            max_tokens=4096,                    # Allow a long response
            messages=[
                {
                    "role": "user",
                    "content": build_prompt(text)
                }
            ]
        )

        # Get the raw text response from Claude
        raw_response = message.content[0].text.strip()

        # Clean up any accidental markdown code fences Claude might add
        if raw_response.startswith("```"):
            raw_response = raw_response.split("```")[1]
            if raw_response.startswith("json"):
                raw_response = raw_response[4:]
        if raw_response.endswith("```"):
            raw_response = raw_response[:-3]

        # Parse the JSON string into a Python dictionary
        study_guide = json.loads(raw_response.strip())

        # Add metadata to the response
        study_guide["source"] = filename_used if filename_used else "Pasted Text"
        study_guide["word_count"] = len(text.split())

        return jsonify({"success": True, "data": study_guide})

    except json.JSONDecodeError as e:
        # Claude returned something that isn't valid JSON
        return jsonify({"error": f"AI returned an unexpected format. Please try again. Details: {str(e)}"}), 500

    except anthropic.AuthenticationError:
        return jsonify({"error": "Invalid API key. Please check your .env file."}), 401

    except anthropic.RateLimitError:
        return jsonify({"error": "API rate limit reached. Please wait a moment and try again."}), 429

    except Exception as e:
        return jsonify({"error": f"Something went wrong: {str(e)}"}), 500


# ── Start the Server ─────────────────────────────────────────
if __name__ == "__main__":
    print("=" * 50)
    print("  Study Guide Generator is running!")
    print("  Open: http://127.0.0.1:5000")
    print("=" * 50)
    app.run(debug=True, port=5000)
