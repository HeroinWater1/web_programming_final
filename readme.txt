Community Donation Board
CSS 225 Web Programming Fundamentals - Final Project, Topic 18
Team of 3

ABOUT
A web board where users give away items for free. A donor publishes a listing,
other users request the item, the donor accepts one request and later confirms
the handover.

FEATURES
- Registration, login, logout
- Listing CRUD (create, view, edit, delete)
- Category filter
- Requests for an item
- Donor accepts or rejects requests
- Handover confirmation

BUSINESS RULES
- One listing is one item.
- Only one request can be accepted per listing.
- After handover the item is unavailable.
- Only the donor can edit or delete a listing and decide on its requests.

NOT INCLUDED
Money donations, shipping, payments, beneficiary verification, chat.

TECH STACK
- Frontend: HTML, CSS, vanilla JavaScript (Fetch API, async/await), responsive
- Backend: Python, FastAPI (routers, schemas, models, services), Pydantic v2
- Database: PostgreSQL, SQLAlchemy 2.x, Alembic
- Security: JWT, Argon2 password hashing, ownership checks on the backend
- Tests: at least 6 automated backend tests on a separate PostgreSQL database

DATABASE TABLES
users, donations, requests

PLAN
Day 1     Scope, user scenarios, responsibilities, sketches
Day 2     ER diagram, models, schemas, endpoints, migrations
Day 3     Registration, login, authentication
Day 4     Listing CRUD and ownership checks
Day 5     Frontend pages, connect GET/POST
Day 6     Update/delete, request and handover workflow
Day 7     Validation, UI states, responsive styling
Day 8     Tests and fixes
Day 9     README, demo data, slides, submission
Day 10    Defence rehearsal

TEAM ROLES
Student 1   Database models, migrations, ER diagram, database tests
Student 2   Backend CRUD, business rules, ownership checks, API tests
Student 3   Frontend pages, styling, API/auth integration, UI states
README is shared by all. Everyone writes code and reviews each other's work.
