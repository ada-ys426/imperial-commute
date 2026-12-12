# Imperial Commute

![tag:innovationlab](https://img.shields.io/badge/innovationlab-3D8BD3)
![tag:hackathon](https://img.shields.io/badge/hackathon-5F43F1)

**An ASI:One agent that tells Imperial College London students when to leave for class.**

Tell it your class time, your campus and where you start. It replies with the latest time you can leave, the route, and a backup route on different lines, all from live Transport for London data.

Built for Merry Shipmas 2026, Fetch.ai challenge "Get your agent hired".

## Try it

- **Chat on ASI:One:** https://asi1.ai/ai/agent1q0m7usqqah3pa9xdfp47lp5jy98d7tk9nmhvf9ft2q6t02sf4v7ssgazdjd
- **Agent name:** Imperial Commute
- **Agent address:** `agent1q0m7usqqah3pa9xdfp47lp5jy98d7tk9nmhvf9ft2q6t02sf4v7ssgazdjd`
- **Agentverse profile:** https://agentverse.ai/agents/details/agent1q0m7usqqah3pa9xdfp47lp5jy98d7tk9nmhvf9ft2q6t02sf4v7ssgazdjd/profile

Example messages:

```
10am White City from Acton Town
got a lecture at south ken half 2 monday, coming from ealing broadway
我明天早上十点在白城有课，住 Acton Town 那边
set home Hammersmith        (then just: "tomorrow 2pm South Ken")
```

Example reply:

```
🎓 Class at 10:00 (Sun 13 Dec), White City campus
🚶 Leave Acton Town Underground Station by 09:22 → arrive 09:47 (25 min, 5 min buffer)
Route: Walk to Acton Town (1 min) → 70 bus to Du Cane Road / Wood Lane (16 min) → Walk to 60 WOOD LANE (8 min)
🔁 Backup if that line is down: leave 09:09 → arrive 09:46: District line → Replacement Bus → walk
```

## How it works

```
User in ASI:One
   │  Chat Protocol
   ▼
Imperial Commute agent (hosted on Agentverse)
   1. Acknowledges the message immediately
   2. Understands the request
        - ASI:One model (asi1-mini) extracts time, date, campus and origin
          from free-form English or Chinese
        - Deterministic rules (regex, keywords) are the fallback if the model
          is slow or unavailable
   3. Calls the TfL Journey Planner API, arriving 5 minutes before class
   4. Picks the latest undisrupted journey, plus a backup on different lines
   5. Replies in the chat
```

- **Real tool execution:** every answer comes from the live TfL Unified API (journey planning, stop search, disruption flags). Nothing is simulated.
- **Reliable:** every external call has a timeout. Worst case is about 18 seconds, and a slow TfL gives a clear "try again" message instead of an error.
- **Memory:** your home location is stored per user, so later messages only need a time and a campus.
- **Campuses supported:** South Kensington, White City, Hammersmith, St Mary's, Charing Cross, Silwood Park.

## Fetch.ai technology used

- **uAgents** framework and the **Agent Chat Protocol**
- **Agentverse** hosted agent, registered on the Almanac
- **ASI:One** for discovery and chat, and the **ASI:One API** (`asi1-mini`) for language understanding

## Run your own copy

1. On [Agentverse](https://agentverse.ai), create a hosted Blank Agent and paste `agent.py` into the editor.
2. Add Agent Secrets:
   - `TFL_APP_KEY` (required): free key from https://api-portal.tfl.gov.uk
   - `ASI_ONE_API_KEY` (optional): key from the Developer page on https://asi1.ai. Without it the agent uses rules only.
3. Start the agent and open "Chat with Agent".

No keys are stored in this repository.

## Roadmap

- Save a weekly timetable and answer "when do I leave for my next class?"
- ASI:One interactive cards for the route
- Split into a timetable agent and a travel agent

## Data

Powered by TfL Open Data. Contains OS data © Crown copyright and database rights 2016 and Geomni UK Map data © and database rights 2019.
