client<llm> GEMINI_FLASH_LITE_2_5 {
  provider "openai-generic"
  options {
    base_url https://openrouter.ai/api/v1
    api_key env.OPENROUTER_API_KEY
    model "google/gemini-2.5-flash-lite-preview-06-17"
  }
}