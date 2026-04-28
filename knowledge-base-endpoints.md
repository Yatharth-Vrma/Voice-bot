# Knowledge Base Upload Endpoints

Use these Django endpoints to push company-specific knowledge documents to ElevenLabs. All routes expect the company name so the backend can look up the correct agent id.

- `POST /knowledge-base/text/`  
  Body type: JSON (`Content-Type: application/json`)  
  Required fields:  
  - `company_name` (string)  
  - `content` (string) – plain text to index

- `POST /knowledge-base/url/`  
  Body type: JSON (`Content-Type: application/json`)  
  Required fields:  
  - `company_name` (string)  
  - `url` (string) – publicly reachable page to scrape

- `POST /knowledge-base/file/`  
  Body type: multipart form-data  
  Required fields:  
  - `company_name` (text field)  
  - `file` (file field) – supported formats follow ElevenLabs limits

Responses contain the resolved `agent_id`, the stored document metadata, and `knowledge_base_count` showing how many knowledge items now exist for that agent.
