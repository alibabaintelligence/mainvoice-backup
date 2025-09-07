
client<llm> GEMINI_FLASH_2_5 {
  provider "google-ai"
  options {
    model "gemini-2.5-flash-preview-05-20"
  }
}

client<llm> GEMINI_PRO_2_5 {
  provider "google-ai"
  options {
    model "gemini-2.5-pro"
  }
}