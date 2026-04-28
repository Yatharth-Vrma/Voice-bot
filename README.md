# Voice Agent ElevenLabs

A Django-based voice agent platform integrating ElevenLabs voice technologies. This project provides a sophisticated backend for managing voice interactions, call details, and related data for automated agents. It enables creation and management of AI-powered voice agents that can handle customer interactions with natural language processing capabilities.


### Core Features
- **Advanced Voice Agent Management**
  - Create and configure voice agents with custom parameters
  - Set up agent personalities and conversation styles
  - Define response templates and conversation flows
  - Monitor agent performance and metrics

- **Comprehensive Call Management**
  - Detailed call tracking and logging
  - Real-time transcription with timestamp markers
  - Call sentiment analysis
  - Conversation history storage
  - Custom data structure for call outcomes

- **Real-time Communication**
  - WebSocket-based live updates via Django Channels
  - Bi-directional communication for instant updates
  - Real-time transcript streaming
  - Live call status monitoring
  - Instant agent response delivery

## Technology Stack
- Python 3.x
- Django 4.x
- Django Channels
- Django REST Framework (if used)
- ElevenLabs API integration

## Project Structure

### Directory Layout
```
voice-agent-elevenlabs/
│
├── main.py                 # Main application entry point
│   └── Core initialization and configuration
│
├── manage.py              # Django's command-line utility
│   └── Project management commands
│
├── requirements.txt       # Project dependencies
│
├── app/                   # Core Django Application
│   ├── consumers.py      # WebSocket consumers
│   │   ├── VoiceAgentConsumer - Handles real-time voice communication
│   │   ├── CallStatusConsumer - Manages call status updates
│   │   └── TranscriptConsumer - Handles real-time transcription
│   ├── models.py         # Database models
│   │   ├── VoiceAgent - Agent configuration and settings
│   │   ├── CallStatus - Call state and metadata
│   │   ├── PostCallDetails - Call outcomes and transcripts
│   │   └── Custom model managers and methods
│   ├── routing.py        # WebSocket routing configuration
│   ├── urls.py           # URL patterns for HTTP endpoints
│   ├── utils.py          # Utility functions and helpers
│   │   ├── Transcription processing
│   │   ├── ElevenLabs API integration
│   │   └── Data validation and formatting
│   ├── views.py          # HTTP request handlers
│   │   ├── API endpoints
│   │   ├── WebSocket views
│   │   └── Admin views
│   └── migrations/       # Database migrations
│       └── Version controlled schema changes
│
├── project/              # Django Project Configuration
│   ├── __init__.py      # Project initializer
│   ├── asgi.py          # ASGI configuration for Channels
│   ├── routing.py       # Project-level WebSocket routing
│   ├── settings.py      # Core settings and configurations
│   │   ├── Database configuration
│   │   ├── Middleware setup
│   │   ├── Authentication settings
│   │   └── Third-party integrations
│   ├── urls.py          # Project URL configuration
│   └── wsgi.py          # WSGI configuration for deployment
│
└── templates/           # HTML Templates
    └── index.html      # Main application interface
```

### Key Components

#### Models (`app/models.py`)
- **VoiceAgent**: Stores agent configurations, personalities, and settings
- **CallStatus**: Tracks real-time call states and metadata
- **PostCallDetails**: Records call outcomes, transcripts, and analytics

#### Views (`app/views.py`)
- REST API endpoints for agent management
- WebSocket view handlers
- Admin interface views
- Authentication views

#### Consumers (`app/consumers.py`)
- Real-time WebSocket handlers
- Voice stream processing
- Status updates
- Transcript streaming

#### Utils (`app/utils.py`)
- ElevenLabs API integration
- Audio processing utilities
- Data validation
- Helper functions



## Installation Instructions

1. **Clone the repository**
   ```sh
   git clone https://github.com/teamcur8/voice-agent-elevenlabs.git
   cd voice-agent-elevenlabs
   ```

2. **Set up a virtual environment**
   ```sh
   python -m venv venv
   # On Windows:
   venv\Scripts\activate
   # On Unix or MacOS:
   source venv/bin/activate
   ```

3. **Install dependencies**
   ```sh
   pip install -r requirements.txt
   ```


4. **Run database migrations**
   ```sh
   python manage.py migrate
   ```

5. **Start the development server**
   ```sh
   python manage.py runserver
   ```

## Usage


### Voice Agent Management
1. Create a new voice agent through the admin interface
2. Configure agent parameters:
   - Voice settings (pitch, speed, style)
   - Conversation flow rules
   - Response templates
   - Custom behaviors

### Call Management
1. Initialize calls via API endpoint
2. Monitor live calls through WebSocket interface
3. Access call analytics and transcripts
4. Export call data and reports

### API Integration
1. Authentication:
   ```sh
   # Get authentication token
   curl -X POST http://localhost:8000/api/token/ \
        -H "Content-Type: application/json" \
        -d '{"username": "your_username", "password": "your_password"}'
   ```

2. Start Call:
   ```sh
   curl -X POST http://localhost:8000/api/calls/ \
        -H "Authorization: Bearer your_token" \
        -H "Content-Type: application/json" \
        -d '{"agent_id": "agent_id", "customer_id": "customer_id"}'
   ```

## API Documentation

### REST Endpoints
- `/api/agents/` - Voice agent management
- `/api/calls/` - Call operations
- `/api/transcripts/` - Transcript access
- `/api/analytics/` - Performance metrics

### WebSocket Endpoints
- `/ws/agent/{agent_id}/` - Real-time agent communication
- `/ws/call/{call_id}/` - Live call monitoring
- `/ws/transcript/{call_id}/` - Real-time transcription

