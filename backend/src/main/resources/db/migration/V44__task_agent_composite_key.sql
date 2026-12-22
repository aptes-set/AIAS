-- Agent ids such as "main" are task-scoped; the ledger key must include task_id.
ALTER TABLE task_agent
  DROP PRIMARY KEY,
  ADD PRIMARY KEY (task_id, id);
