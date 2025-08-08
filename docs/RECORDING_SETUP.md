# Call Recording Setup Guide

This guide explains how to set up call recording for the voice assistant with Google Cloud Storage.

## Overview

The system uses LiveKit's Egress API to record calls and automatically uploads them to cloud storage (Google Cloud Storage or AWS S3).

## Prerequisites

1. LiveKit Server with Egress enabled
2. Google Cloud Storage account (or AWS S3)
3. Service account credentials for GCS

## Google Cloud Storage Setup

### 1. Create a GCS Bucket

```bash
# Using gcloud CLI
gcloud storage buckets create gs://restaurant-call-recordings --location=us-central1
```

### 2. Create a Service Account

```bash
# Create service account
gcloud iam service-accounts create call-recording-uploader \
    --display-name="Call Recording Uploader"

# Grant storage permissions
gcloud projects add-iam-policy-binding YOUR_PROJECT_ID \
    --member="serviceAccount:call-recording-uploader@YOUR_PROJECT_ID.iam.gserviceaccount.com" \
    --role="roles/storage.objectAdmin"

# Create key file
gcloud iam service-accounts keys create ./gcs-credentials.json \
    --iam-account=call-recording-uploader@YOUR_PROJECT_ID.iam.gserviceaccount.com
```

### 3. Configure Environment Variables

Add to your `.env.local` file:

```env
# Recording Configuration
ENABLE_RECORDING=true
STORAGE_PROVIDER=gcs

# Google Cloud Storage
GCS_BUCKET_NAME=restaurant-call-recordings
GOOGLE_APPLICATION_CREDENTIALS=./gcs-credentials.json
```

## AWS S3 Setup (Future)

When S3 support is implemented:

```env
# Recording Configuration
ENABLE_RECORDING=true
STORAGE_PROVIDER=s3

# AWS S3
S3_BUCKET_NAME=restaurant-call-recordings
AWS_REGION=us-east-1
AWS_ACCESS_KEY_ID=your-access-key
AWS_SECRET_ACCESS_KEY=your-secret-key
```

## Recording Format

Recordings are saved with the following structure:
- **Format**: OGG (Opus codec) - efficient for voice
- **Path**: `recordings/YYYY/MM/DD/call_{session_id}_{HHMMSS}.ogg`
- **Metadata**: JSON file with call details saved alongside

## Testing

1. Install dependencies:
```bash
pip install google-cloud-storage
```

2. Test GCS connection:
```python
from google.cloud import storage
client = storage.Client()
bucket = client.bucket('restaurant-call-recordings')
print(f"Bucket exists: {bucket.exists()}")
```

3. Make a test call and check:
   - LiveKit logs show "Started recording with egress ID"
   - GCS bucket contains the recording after call ends
   - Metadata JSON is uploaded alongside

## Troubleshooting

### Recording not starting
- Check LiveKit server has Egress enabled
- Verify LIVEKIT_API_KEY and LIVEKIT_API_SECRET are correct
- Check logs for "Failed to start recording" errors

### Files not uploading to GCS
- Verify service account has Storage Object Admin role
- Check GOOGLE_APPLICATION_CREDENTIALS path is correct
- Test GCS connection separately

### Performance considerations
- Recordings are processed by LiveKit Egress, not the agent
- No impact on call quality or latency
- Storage costs: ~$0.02/GB/month for GCS Standard

## Security Notes

1. **Service Account**: Use minimal permissions (only bucket access)
2. **Signed URLs**: Recordings use 7-day expiring signed URLs
3. **Encryption**: GCS encrypts at rest by default
4. **Access Control**: Set bucket to private, use signed URLs for access

## Webhook Integration (Optional)

To get notified when recordings are ready, implement a webhook endpoint:

```python
@app.post("/webhook/egress")
async def egress_webhook(request: Request):
    data = await request.json()
    if data["status"] == "complete":
        # Recording is ready
        egress_id = data["egress_id"]
        file_url = data["file_results"][0]["download_url"]
        # Update your database with the recording URL
```

Configure webhook in LiveKit Egress start request.