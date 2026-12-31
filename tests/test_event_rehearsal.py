"""A full event load, including four graders racing to submit 1,080 slips."""

from concurrent.futures import ThreadPoolExecutor
import statistics
import time

from conftest import import_workbook, login, state


def test_sixty_team_four_grader_rehearsal(contest):
    response = import_workbook(
        contest["client"], contest["admin"],
        teams=[(n, f"Practice Team {n:02d}") for n in range(1, 61)],
        answers=[(n, n * 100, f"Synthetic question {n}") for n in range(1, 14)],
        settings={"question_count": 13, "slip_limit": 18},
    )
    assert response.status_code == 200, response.text
    graders = [login(contest["client"], f"Rehearsal grader {n + 1}", contest["app"].state.grader_code) for n in range(4)]

    def grader_run(grader_number):
        elapsed = []
        for team in range(grader_number + 1, 61, 4):
            # Deliver slips in descending order to rehearse physical arrival disorder.
            for number in range(18, 0, -1):
                question = (number - 1) % 13 + 1
                answer = question * 100
                started = time.perf_counter()
                result = contest["client"].post(
                    "/api/slips", headers=graders[grader_number],
                    json={"line": f"{team} {number} {question} {answer - 10} {answer + 10 + number}"},
                )
                elapsed.append(time.perf_counter() - started)
                assert result.status_code == 201, result.text
        return elapsed

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        batches = list(pool.map(grader_run, range(4)))
    elapsed = [duration for batch in batches for duration in batch]
    snapshot = state(contest)
    assert len(snapshot["slips"]) == 1080
    assert len(snapshot["standings"]) == 60
    assert all(row["slips_used"] == 18 and row["good_count"] == 13 for row in snapshot["standings"])
    assert all(int(row["score"]) == 23 for row in snapshot["standings"])
    assert sum(row["counting"] for row in snapshot["slips"]) == 60 * 13
    assert len({row["grader"] for row in snapshot["slips"]}) == 4
    # Timing is reported instead of a flaky hard threshold on shared CI machines.
    print(f"\n1,080 slips / 4 graders: {time.perf_counter()-started:.2f}s total; "
          f"median {statistics.median(elapsed)*1000:.1f}ms; "
          f"p95 {sorted(elapsed)[int(len(elapsed)*.95)]*1000:.1f}ms")
