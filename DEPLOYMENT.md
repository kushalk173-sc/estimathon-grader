# Host a shared contest

For a room with one trusted network, use the [local setup](README.md#connect-the-other-graders). For graders on different networks, the included [Dockerfile](Dockerfile) runs one Python server with a persistent SQLite database. The source repository contains no hosted contest, team list or staff credentials.

## Prepare the service

1. Build the Dockerfile at the repository root. It installs [the runtime dependencies](requirements-cloud.txt) and starts [cloud_start.py](cloud_start.py).
2. Attach a persistent, writable volume at `/data`. The server stores the contest, SQLite journal files and automatic backups together there. Use one replica and one worker for this contest.
3. Route an HTTPS domain to the service at its assigned port. Serve the application at the root of the domain so the public pages, assets and API share the same origin.
4. Supply the environment settings below through the hosting service. Store the two staff codes as separate secrets.
5. Set the health check to `GET /api/health`. A healthy server responds with HTTP 200 and `"ok": true`.

## Environment settings

| Name | Value |
| --- | --- |
| `RAILWAY_VOLUME_MOUNT_PATH` | `/data`. The startup check requires this exact mount path, including when running the image outside Railway. |
| `ESTIMATHON_DB` | `/data/contest.db` |
| `PORT` | The internal listening port, from 1 through 65535. |
| `ESTIMATHON_PUBLIC_ORIGIN` | The event's HTTPS origin without a path, credentials, query or fragment. The app uses this address for invitations and registration QR codes. |
| `ESTIMATHON_ADMIN_CODE` | A private organizer code, 24–100 characters long. Use letters A–Z and a–z, digits, hyphens or underscores. |
| `ESTIMATHON_GRADER_CODE` | A different code for grading staff, using the same character and length limits. |
| `ESTIMATHON_SEED_DEMO` | Leave unset or use `0` for an event. Use `1` only on a separate practice volume to populate a newly created database. |

Generate each code independently in a password manager. Keep the organizer code with the person responsible for the contest. The database saves the original codes on first initialization. Changing the environment later or resetting an event leaves those codes and existing sessions intact.

## Rehearse before sharing

- Sign in as the organizer in one browser and as a grader in another profile. Check that the invitation in Setup uses the intended domain.
- On the practice service, enter a slip and confirm its result on `/scoreboard` and `/team-results`. Restart the service and verify that the result survives.
- Test public registration on a fresh contest with places available. The built-in demo already has 60 teams and exceeds the 56-team registration limit. Open registration, scan the QR code from the projector, register a fictional team and check its number in Setup. Close registration and check that the QR code disappears.
- Open `/privacy` and `/terms` while signed out. Review the public pages and make sure participants know how to reach the event organizer.
- Start the event with a dedicated database. Keep practice data, access codes, backups, logs and exported workbooks out of the image and repository.

## Preserve the contest

Download a private database backup from Setup before changing the service or clearing a contest. Keep a copy separate from the volume. The backup includes staff sessions and answer keys. The spreadsheet export is useful for results and for reusing a setup. Full recovery requires the SQLite backup.

Follow the [restore procedure](README.md#back-up-and-recover) to verify the backup under a fresh filename on a private computer. Check the team list, most recent grades and scores before resuming work. If you need to return the recovered contest to a hosted service, stop all writers, preserve the old volume and restore a consistent snapshot onto a fresh volume at `/data/contest.db`. Keep the original backup until the recovered service has been checked.
