import os
import logging
import asyncio
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, Any
from abc import ABC, abstractmethod

from google.cloud import storage
# from boto3 import client as boto3_client  # For AWS S3 - uncomment when needed

logger = logging.getLogger(__name__)


class StorageProvider(ABC):
    """Abstract base class for storage providers."""
    
    @abstractmethod
    async def upload_recording(self, file_path: str, destination_name: str) -> str:
        """Upload recording to storage and return the URL."""
        pass
    
    @abstractmethod
    async def delete_recording(self, destination_name: str) -> bool:
        """Delete a recording from storage."""
        pass


class GoogleCloudStorageProvider(StorageProvider):
    """Google Cloud Storage provider for call recordings."""
    
    def __init__(self, bucket_name: str, credentials_path: Optional[str] = None):
        """
        Initialize GCS provider.
        
        Args:
            bucket_name: Name of the GCS bucket
            credentials_path: Path to service account JSON (optional if using default credentials)
        """
        self.bucket_name = bucket_name
        
        if credentials_path:
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = credentials_path
            
        try:
            self.client = storage.Client()
            self.bucket = self.client.bucket(bucket_name)
            logger.info(f"✅ Connected to GCS bucket: {bucket_name}")
        except Exception as e:
            logger.error(f"❌ Failed to connect to GCS: {e}")
            raise
    
    async def upload_recording(self, file_path: str, destination_name: str) -> str:
        """
        Upload recording to Google Cloud Storage.
        
        Args:
            file_path: Local path to the recording file
            destination_name: Destination path in GCS (e.g., "recordings/2024/01/call_123.wav")
            
        Returns:
            Public URL of the uploaded file
        """
        try:
            blob = self.bucket.blob(destination_name)
            
            # Upload file in a thread to avoid blocking
            await asyncio.to_thread(blob.upload_from_filename, file_path)
            
            # Make the blob publicly accessible (optional - remove if you want private files)
            # blob.make_public()
            
            # Generate a signed URL that expires in 7 days (for private access)
            url = blob.generate_signed_url(
                version="v4",
                expiration=datetime.timedelta(days=7),
                method="GET"
            )
            
            logger.info(f"📤 Uploaded recording to GCS: {destination_name}")
            return url
            
        except Exception as e:
            logger.error(f"❌ Failed to upload to GCS: {e}")
            raise
    
    async def delete_recording(self, destination_name: str) -> bool:
        """Delete a recording from GCS."""
        try:
            blob = self.bucket.blob(destination_name)
            await asyncio.to_thread(blob.delete)
            logger.info(f"🗑️ Deleted recording from GCS: {destination_name}")
            return True
        except Exception as e:
            logger.error(f"❌ Failed to delete from GCS: {e}")
            return False


class AWSS3StorageProvider(StorageProvider):
    """AWS S3 storage provider for call recordings (placeholder for future use)."""
    
    def __init__(self, bucket_name: str, region: str = "us-east-1"):
        """
        Initialize S3 provider.
        
        Args:
            bucket_name: Name of the S3 bucket
            region: AWS region
        """
        self.bucket_name = bucket_name
        self.region = region
        # TODO: Initialize boto3 client
        # self.client = boto3_client('s3', region_name=region)
        logger.warning("⚠️ AWS S3 provider not implemented yet")
    
    async def upload_recording(self, file_path: str, destination_name: str) -> str:
        """Upload recording to S3 (not implemented)."""
        raise NotImplementedError("AWS S3 upload not implemented yet")
    
    async def delete_recording(self, destination_name: str) -> bool:
        """Delete recording from S3 (not implemented)."""
        raise NotImplementedError("AWS S3 delete not implemented yet")


class CallRecordingService:
    """Service for managing call recordings."""
    
    def __init__(self, storage_provider: StorageProvider):
        """
        Initialize recording service.
        
        Args:
            storage_provider: Storage provider instance (GCS, S3, etc.)
        """
        self.storage_provider = storage_provider
        self.temp_dir = Path(__file__).parent.parent.parent / "temp_recordings"
        self.temp_dir.mkdir(exist_ok=True)
    
    def get_recording_path(self, session_id: str) -> Path:
        """Get the local temporary path for a recording."""
        return self.temp_dir / f"call_{session_id}.wav"
    
    async def save_and_upload_recording(
        self, 
        session_id: str, 
        metadata: Optional[Dict[str, Any]] = None
    ) -> Optional[str]:
        """
        Save and upload a call recording.
        
        Args:
            session_id: LiveKit session/room ID
            metadata: Optional metadata about the call
            
        Returns:
            URL of the uploaded recording or None if failed
        """
        try:
            local_path = self.get_recording_path(session_id)
            
            # Check if recording exists
            if not local_path.exists():
                logger.warning(f"⚠️ No recording found for session {session_id}")
                return None
            
            # Generate destination path with organized structure
            now = datetime.now()
            destination_name = (
                f"recordings/{now.year}/{now.month:02d}/{now.day:02d}/"
                f"call_{session_id}_{now.strftime('%H%M%S')}.wav"
            )
            
            # Upload to cloud storage
            url = await self.storage_provider.upload_recording(
                str(local_path), 
                destination_name
            )
            
            # Save metadata if provided
            if metadata:
                metadata_path = local_path.with_suffix('.json')
                import json
                with open(metadata_path, 'w') as f:
                    json.dump({
                        **metadata,
                        "recording_url": url,
                        "uploaded_at": now.isoformat()
                    }, f, indent=2)
                
                # Upload metadata too
                metadata_destination = destination_name.replace('.wav', '_metadata.json')
                await self.storage_provider.upload_recording(
                    str(metadata_path),
                    metadata_destination
                )
                
                # Clean up metadata file
                metadata_path.unlink()
            
            # Clean up local recording
            local_path.unlink()
            logger.info(f"🎙️ Recording uploaded and cleaned up for session {session_id}")
            
            return url
            
        except Exception as e:
            logger.error(f"❌ Failed to save/upload recording: {e}")
            return None
    
    async def cleanup_old_recordings(self, days: int = 7):
        """Clean up local recordings older than specified days."""
        try:
            cutoff = datetime.now().timestamp() - (days * 86400)
            
            for recording in self.temp_dir.glob("call_*.wav"):
                if recording.stat().st_mtime < cutoff:
                    recording.unlink()
                    logger.info(f"🗑️ Cleaned up old recording: {recording.name}")
                    
        except Exception as e:
            logger.error(f"❌ Failed to cleanup old recordings: {e}")