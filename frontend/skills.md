# Frontend Module Focus: Web Remote Access Dashboard

You are operating inside the web remote access interface. This is the user portal for visualizing tracking passes, monitoring the ground station live, and letting admins control operations.

## 🛠 Expected Approach
- Modern framework SvelteKit focused on real-time asynchronous updates.
- Real-time data updating via WebSockets or short-polling API hooks to track live Azimuth/Elevation configurations.

## 📌 Implementation Rules
1. **Admin Control Interlocks:**
   - The UI must explicitly flag passes requiring approval with prominent indicators.
   - Admin dashboards must provide a "Force Overwrite" or "Override Pass" toggle to explicitly authorize manual positioning or emergency parking.
2. **Data Presentation:**
   - Display upcoming schedules in an organized, conflict-resolved chronological timeline.
   - Render the live state of the Raspberry Pi tracking loop safely, distinguishing clearly if the worker reports it is running in "Offline Local Cache" fallback mode.
