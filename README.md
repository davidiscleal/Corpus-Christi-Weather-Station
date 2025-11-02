# 🌦️ Local Deployable Disaster Alert System (LDDAS)
### Team Current Affairs
**Members:** Parker Shroader, Ethan Hughes, David Leal

---

## 🧭 Project Overview

The **Local Deployable Disaster Alert System (LDDAS)** is a rapid-deployment micro-weather monitoring network designed to provide localized flood and weather warnings in vulnerable coastal regions like Corpus Christi, Texas.  
Our system combines **low-cost IoT sensor nodes**, **machine learning nowcasting**, and a **real-time web dashboard** to deliver timely, accessible environmental data to communities before, during, and after severe weather events.

---

## ⚠️ The Problem

Current weather alert systems rely heavily on large-scale infrastructure and regional data aggregation. While effective for general forecasting, these systems often **lack the spatial resolution** needed to warn specific neighborhoods or communities about **rapidly developing local hazards** such as flash floods or sudden rainfall surges.

During extreme weather events, residents in low-lying coastal areas frequently experience **communication delays** and **data blind spots**, leaving them vulnerable to sudden flooding or power-related infrastructure failures.

---

## 💡 The Solution

Our solution is a **self-contained, locally hosted network** that captures and visualizes real-time environmental data from distributed micro-weather stations.  
Each station collects:
-  **Temperature** and **Humidity** (via DHT11)
-  **Water Level** (via Ultrasonic Sensor)
-  **Light Intensity** (via LDR Sensor)

Data is transmitted via **ESP-NOW** to a centralized **gateway node**, which uploads live readings to a **FastAPI backend** with a **SQLite database**.  
The **frontend dashboard** (built with Chart.js, HTML, CSS, and JavaScript) continuously updates to display live environmental conditions, historical graphs, and machine-learning-based nowcasts.

A built-in **AI nowcasting module** predicts short-term environmental changes, such as rapid water-level increases, and provides **flood risk alerts** through the web interface.

---

## 🧰 Technologies Used

**Hardware:**
- ESP32 microcontrollers (sensor node and gateway)
- DHT11, HC-SR04 Ultrasonic, and LDR sensors
- Custom voltage divider and signal conditioning circuits

**Backend:**
- [FastAPI](https://fastapi.tiangolo.com/) for RESTful endpoints
- [SQLite3](https://www.sqlite.org/) for local data persistence
- [SQLAlchemy](https://www.sqlalchemy.org/) for ORM and schema handling

**Frontend:**
- [Chart.js](https://www.chartjs.org/) for real-time graphing
- HTML5, CSS3, and Vanilla JavaScript for responsive UI

**AI / Data Processing:**
- Python Machine Learning Model for short-term nowcasting
- Async serial worker for continuous ESP32 data ingestion

**Integration:**
- Cross-origin handling via CORS middleware
- Real-time updates through async streaming endpoints

---

## 🧩 Challenges Faced

- Ensuring **reliable ESP-NOW communication** between multiple sensor nodes under interference and variable signal strength conditions.
- Developing a **resilient FastAPI backend** capable of continuous streaming without data loss or blocking.
- Creating **real-time Chart.js visualizations** that dynamically update while maintaining performance.
- Designing a **compact, cost-effective hardware architecture** that could be replicated for rapid deployment.
- Implementing **machine learning predictions** within a lightweight local system environment.

---

## 🚀 Future Plans

- **City-Wide Sensor Network:** Expand deployment to cover local communities across Corpus Christi for granular, street-level weather awareness.
- **Community-Focused Alerts:** Deliver localized push notifications and SMS warnings for flood risks.
- **Inexpensive Rapid Implementation:** Optimize design for mass production using off-the-shelf components.
- **Improved AI Models:** Train on larger datasets for more accurate nowcasting and predictive flood analytics.
- **Integration with Civic Infrastructure:** Share data with municipal emergency management and university research labs.

---

## 🏁 Summary

**LDDAS** represents an affordable, scalable, and community-driven approach to environmental monitoring. By combining **edge-level IoT sensing** with **AI-driven analytics** and a **web-based visualization platform**, our system empowers local residents and researchers to **anticipate and mitigate flood hazards** — before disaster strikes.

---

