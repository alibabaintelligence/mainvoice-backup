# Agent and Schedule Management API

This document provides instructions on how to manage the voice agent's availability and schedule using the provided API endpoints.

**Base URL:** `https://voice-assistant.fly.dev`

---

## 1. Get Current Agent Status

Provides the current status of the agent, including the manual override, schedule, and current time.

- **Method:** `GET`
- **URL:** `/status`

### Example Request

```bash
curl https://voice-assistant.fly.dev/status
```

### Example Response

```json
{
  "agent_on_service": true,
  "store_open": true,
  "agent_is_active": true,
  "current_time": "2025-09-02T10:00:00-06:00",
  "schedule": {
    "monday": { "start": "09:00", "end": "18:00" },
    "tuesday": { "start": "09:00", "end": "18:00" },
    "wednesday": { "start": "09:00", "end": "18:00" },
    "thursday": { "start": "09:00", "end": "18:00" },
    "friday": { "start": "09:00", "end": "18:00" },
    "saturday": { "start": "10:00", "end": "16:00" },
    "sunday": { "start": null, "end": null }
  }
}
```

- `agent_on_service`: (boolean) Manual on/off switch. If `false`, the agent is always off.
- `store_open`: (boolean) Indicates if the current time is within the scheduled opening hours.
- `agent_is_active`: (boolean) The final status of the agent. `true` only if `agent_on_service` is `true` and `store_open` is `true`.

---

## 2. Update Agent On/Off Status

Manually turns the agent on or off. This is the highest priority setting. If the agent is turned off here, it will not answer calls regardless of the schedule.

- **Method:** `POST`
- **URL:** `/webhook/agent-status`
- **Body:** `application/json`

### Request Body

```json
{
  "agent_on_service": boolean
}
```

- `agent_on_service`: Set to `true` to turn the agent on, `false` to turn it off.

### Example Request

```bash
curl -X POST https://voice-assistant.fly.dev/webhook/agent-status \
-H "Content-Type: application/json" \
-d '{
  "agent_on_service": false
}'
```

---

## 3. Update Weekly Schedule

Updates the weekly schedule and timezone for the agent.

- **Method:** `POST`
- **URL:** `/webhook/schedule`
- **Body:** `application/json`

### Request Body

```json
{
  "timezone": "America/Mexico_City",
  "schedule": {
    "monday": { "start": "09:00", "end": "18:00" },
    "tuesday": { "start": "09:00", "end": "18:00" },
    "wednesday": { "start": "09:00", "end": "18:00" },
    "thursday": { "start": "09:00", "end": "18:00" },
    "friday": { "start": "09:00", "end": "18:00" },
    "saturday": { "start": "10:00", "end": "16:00" },
    "sunday": { "start": null, "end": null }
  }
}
```

- `timezone`: A valid timezone name (e.g., "America/Mexico_City", "UTC").
- `schedule`: An object with keys for each day of the week in lowercase.
  - `start`: The opening time in "HH:MM" format (24-hour).
  - `end`: The closing time in "HH:MM" format (24-hour).
  - To mark a day as closed, set `start` and `end` to `null`.

### Example Request

```bash
curl -X POST https://voice-assistant.fly.dev/webhook/schedule \
-H "Content-Type: application/json" \
-d '{
  "timezone": "America/New_York",
  "schedule": {
    "monday": { "start": "10:00", "end": "19:00" },
    "tuesday": { "start": "10:00", "end": "19:00" },
    "wednesday": { "start": "10:00", "end": "19:00" },
    "thursday": { "start": "10:00", "end": "19:00" },
    "friday": { "start": "10:00", "end": "21:00" },
    "saturday": { "start": "12:00", "end": "21:00" },
    "sunday": { "start": null, "end": null }
  }
}'
```
