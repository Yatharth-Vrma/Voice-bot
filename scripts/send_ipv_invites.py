import os
import sys
import django
import csv
import logging

# Setup Django environment
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'project.settings')
django.setup()

from app.services.whatsapp import send_whatsapp_template
from django.conf import settings

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

def send_invites():
    csv_file_path = os.path.join(settings.BASE_DIR, 'sheet', 'ipv.csv')
    
    if not os.path.exists(csv_file_path):
        logger.error(f"CSV file not found at {csv_file_path}")
        return

    logger.info(f"Reading CSV from {csv_file_path}")
    
    try:
        with open(csv_file_path, mode='r', newline='', encoding='utf-8-sig') as file:
            reader = csv.DictReader(file)
            for row in reader:
                name = row.get('name')
                phone_number = row.get('phone_number')
                
                if not name or not phone_number:
                    logger.warning(f"Skipping row with missing data: {row}")
                    continue
                
                # Format phone number: Remove '+' if present, ensure country code
                # Wati usually expects country code. Assuming CSV has it or we default to 91?
                # User's CSV snippet: "8299585776". This is missing country code 91.
                # User's other snippet in main.py: "+918299585776".
                # I should probably ensure it has country code.
                
                clean_number = phone_number.strip().replace('+', '').replace(' ', '')
                if len(clean_number) == 10:
                    clean_number = f"91{clean_number}"
                elif len(clean_number) == 12 and clean_number.startswith('91'):
                    clean_number = f"{clean_number}"
                
                logger.info(f"Sending invite to {name} ({clean_number})...")
                
                # Template "ipv" parameters: {{name}}
                # Based on user request:
                # "TemplateParamMapping": [{"Index": 1, "ParamName": "name"}]
                # "CustomParams": [{"ParamName": "name", "ParamValue": "there"}]
                
                # Wati parameters
                parameters = [
                    {"name": "name", "value": name}
                ]
                
                response = send_whatsapp_template(clean_number, "ipv", components=parameters)
                
                logger.info(f"Response for {name}: {response}")
                
                if response and response.get("result", True) is not False:
                     # Wati sometimes returns {result: true} or just the message object.
                     # If it returns {result: false}, then it failed.
                    logger.info(f"Successfully sent invite to {name}")
                else:
                    logger.error(f"Failed to send invite to {name}")
                    
    except Exception as e:
        logger.error(f"Error processing CSV: {e}")

if __name__ == "__main__":
    send_invites()
