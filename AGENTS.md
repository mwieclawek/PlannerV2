# Zasady pracy w repozytorium PlannerV2

## Workflow Git, dokumentacji i wydań

1. **Commity po każdym feature**
   - Po ukończeniu każdej funkcji lub poprawki (po przejściu odpowiednich testów) od razu twórz logiczny, lokalny commit na bieżącej gałęzi.
   - Stosuj spójne komunikaty Conventional Commits (np. `feat(...)`, `fix(...)`, `chore(...)`, `docs(...)`).

2. **Push i tag wyłącznie na wyraźne polecenie użytkownika**
   - Nie wykonuj `git push` samodzielnie — wypychaj zmiany dopiero wtedy, gdy użytkownik wyraźnie o to poprosi.
   - Nie twórz ani nie wypychaj tagów Git bez wyraźnego polecenia użytkownika.

3. **Aktualizacja dokumentacji przy każdym `push` (sync)**
   - Przed każdym wypchnięciem zmian na remote zaktualizuj całą dokumentację projektu:
     - `README.md`
     - `ARCHITECTURE.md`
     - `USER_GUIDE.md`
     - `QUICKSTART.md`
     - `UI_DESIGN.md`
     - `TEST_PLAN.md`
     - `backend/README.md`
     - `backend/tests/README.md`
     - `frontend/README.md`
   - Zacommituj zmiany w dokumentacji osobnym commitem (np. `docs: ...`) i dopiero wtedy wykonaj `git push`.

4. **Aktualizacja changeloga przy każdym tagu (release)**
   - Przy tworzeniu taga wydania (np. `vX.Y.Z`) najpierw zaktualizuj `CHANGELOG.md` (release notes dla nowej wersji), zacommituj zmianę, utwórz tag i wypchnij gałąź wraz z tagiem.
   - Nie modyfikuj `CHANGELOG.md` przy zwykłym `push` bez tworzenia taga, chyba że użytkownik wyraźnie o to poprosi.
