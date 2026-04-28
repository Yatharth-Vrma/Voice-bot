import json
from channels.generic.websocket import WebsocketConsumer, AsyncWebsocketConsumer
from elevenlabs.client import ElevenLabs
from elevenlabs.conversational_ai.conversation import Conversation
from elevenlabs.conversational_ai.default_audio_interface import DefaultAudioInterface

class VoiceConsumer(WebsocketConsumer):
    def connect(self):
        self.accept()
        self.lab = ElevenLabs(api_key="<YOUR_ELEVENLABS_API_KEY>")
        self.conv = Conversation(
            self.lab,
            agent_id="<YOUR_AGENT_ID>",
            requires_auth=True,
            audio_interface=DefaultAudioInterface()
        )
        self.conv.callback_agent_response = self.send_agent_audio
        self.conv.start_conversation()

    def receive(self, text_data=None, bytes_data=None):
        if bytes_data:
            self.conv.send_audio_to_model(bytes_data)

    def send_agent_audio(self, audio_bytes):
        self.send(bytes_data=audio_bytes)

    def disconnect(self, code):
        self.conv.end_conversation()


class TranscriptConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.call_id = self.scope["url_route"]["kwargs"]["call_id"]
        self.group_name = f"transcript_{self.call_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

        await self.send(
            text_data=json.dumps(
                {
                    "event": "transcription.connected",
                    "call_id": self.call_id,
                }
            )
        )

    async def disconnect(self, close_code):
        await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def transcript_message(self, event):
        await self.send(text_data=json.dumps(event.get("payload", {})))
