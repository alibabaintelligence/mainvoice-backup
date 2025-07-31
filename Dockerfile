FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements and install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create calls directory for logs
RUN mkdir -p calls

# Generate BAML client
RUN baml-cli generate

# Expose port
EXPOSE 8080

# Run the agent  
CMD ["python", "run.py", "start"]