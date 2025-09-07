# Voice Assistant API - GET Endpoints Documentation

**Base URL:** `https://voice-assistant.fly.dev/`

## Overview

This API provides GET endpoints for retrieving menu data, agent status, and schedule information for the restaurant voice assistant.

---

## 1. Health Check Endpoints

### GET `/`
**Description:** Basic health check endpoint

**Response:**
```json
{
  "status": "ok",
  "message": "Voice agent is running"
}
```

**Example:**
```bash
curl https://voice-assistant.fly.dev/
```

---

### GET `/health`
**Description:** Detailed health check endpoint

**Response:**
```json
{
  "status": "healthy",
  "service": "restaurant-voice-assistant"
}
```

**Example:**
```bash
curl https://voice-assistant.fly.dev/health
```

---

## 2. Menu Endpoints

### GET `/menu`
**Description:** Retrieve the current restaurant menu data

**Response:**
```json
{
  "restaurant_id": "todo_empanadas",
  "restaurant_name": "Todo Empanadas",
  "combos": [
    {
      "id": "combo_con_todo",
      "name": "Combo Con Todo (2 empanadas + papas + refresco)",
      "price": 139,
      "description": "Incluye 2 empanadas a elegir, papas gauchas y refresco",
      "available_modifiers": ["soda"],
      "required_components": [
        {
          "type": "empanada",
          "quantity": 2
        },
        {
          "type": "soda",
          "quantity": 1
        }
      ]
    }
  ],
  "categories": [
    {
      "name": "Combos",
      "id": "combos",
      "comment": "Categoria temporal para facilitar validacion, NO son diferentes a los combos listados en la seccion de combos arriba, NO duplicar combos, comparten ID",
      "items": [
        {
          "id": "combo_con_todo",
          "name": "Combo Con Todo (2 empanadas + papas + refresco)",
          "price": 139
        }
      ]
    },
    {
      "name": "Empanadas",
      "id": "empanadas",
      "items": [
        {
          "id": "empanada_queso",
          "name": "Empanada de Queso",
          "price": 35,
          "description": "Deliciosa empanada rellena de queso"
        }
      ]
    }
  ],
  "modifiers": [
    {
      "name": "Refresco",
      "id": "soda",
      "comment": "No tiene precio unitario, solo se puede pedir en combos",
      "options": [
        {
          "id": "coca_cola",
          "name": "Coca Cola"
        },
        {
          "id": "sprite",
          "name": "Sprite"
        }
      ]
    }
  ]
}
```

**Error Responses:**
- `404 Not Found`: Menu data not found
- `500 Internal Server Error`: Failed to read menu data

**Example:**
```bash
curl https://voice-assistant.fly.dev/menu
```

---

## 3. Agent Status & Schedule Endpoints

### GET `/status`
**Description:** Get current agent status, schedule, and timezone information

**Response:**
```json
{
  "agent_on_service": true,
  "store_open": true,
  "agent_is_active": true,
  "current_time": "2025-09-03T16:30:00-06:00",
  "schedule": {
    "monday": { "start": "11:00", "end": "21:00" },
    "tuesday": { "start": "11:00", "end": "21:00" },
    "wednesday": { "start": "11:00", "end": "21:00" },
    "thursday": { "start": "11:00", "end": "21:00" },
    "friday": { "start": "11:00", "end": "21:00" },
    "saturday": { "start": "11:00", "end": "21:00" },
    "sunday": { "start": "11:00", "end": "21:00" }
  }
}
```

**Response Fields:**
- `agent_on_service` (boolean): Whether the agent is manually enabled/disabled
- `store_open` (boolean): Whether the current time is within business hours
- `agent_is_active` (boolean): Overall agent status (combines manual setting + schedule)
- `current_time` (string): Current time in ISO format with timezone
- `schedule` (object): Weekly schedule with start/end times for each day

**Error Responses:**
- `400 Bad Request`: Unknown timezone configured

**Example:**
```bash
curl https://voice-assistant.fly.dev/status
```

---

## Response Status Codes

| Code | Description |
|------|-------------|
| 200  | Success |
| 400  | Bad Request (invalid timezone) |
| 404  | Not Found (menu data missing) |
| 500  | Internal Server Error |

---

## Usage Examples

### Check if the service is running:
```bash
curl https://voice-assistant.fly.dev/health
```

### Get current menu for display:
```bash
curl https://voice-assistant.fly.dev/menu | jq '.restaurant_name'
```

### Check if agent is currently active:
```bash
curl https://voice-assistant.fly.dev/status | jq '.agent_is_active'
```

### Get current business hours status:
```bash
curl https://voice-assistant.fly.dev/status | jq '.store_open'
```

---

## Notes

- All endpoints return JSON responses
- The `/status` endpoint shows real-time information based on the configured timezone
- The `/menu` endpoint returns the complete menu structure including combos, categories, and modifiers
- Agent status combines both manual on/off setting and business hours schedule
- All times are handled in the configured timezone (default: America/Mexico_City)
