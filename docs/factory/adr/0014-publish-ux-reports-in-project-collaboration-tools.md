# Publish UX reports in each project's collaboration tools

UX reports and human discussion live in a project-configured collaboration destination: Confluence for GridX and Notion for personal projects. Linear retains the factory's execution record and links to the report; portable structured findings and evidence keep publishing destinations replaceable.

This extends [ADR 0001](0001-factory-tracker-is-the-record.md): projects may receive a UX report as well as implementation and concluding ticket comments. Publishing the report lets project participants review evidence where they already collaborate, while factory plans, execution decisions, and escalations remain on the Factory ticket.

We chose existing collaboration tools over a custom audit application or Figma as the primary report destination. The first version uses generated numbered screenshot highlights and detail crops, with native comments on findings. It supports requested reviews feeding selected work into the factory; a general UX gate before PR promotion remains deferred. Plans originating from UX findings include scoped revalidation as an acceptance requirement. The owner authorizes work through the Factory ticket's Backlog → Ready transition; retrieved feedback supplies context. [ADR 0015](0015-preserve-validation-evidence-and-assessment-history.md) records the assessment-history boundary.

The project's destination also retains a downloadable audit package with structured findings, original screenshots and assessment history. Linear records its location and publication identifiers. This keeps recovery independent of the original runner's temporary files, without introducing a separate artifact service.

Each new walkthrough, including revalidation, publishes a new linked report. Preserve the earlier report and its discussions; revisions based solely on human feedback retain their assessment history. Each project explicitly configures the destination account and parent location, retaining that location's existing access settings.
