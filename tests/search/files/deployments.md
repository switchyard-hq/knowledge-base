# Deployments

## When to release

Release on Mondays to Thursdays before three in the afternoon. Nothing goes out on a Friday or on the day before a holiday.

## Going back to the last version

If the error rate doubles after a release, run the rollback job in the pipeline. It puts the previous image back in about two minutes.

## Database changes

Ship a schema change one release before the code that needs it, so that the old and the new version can both run.

## Feature switches

New behaviour starts behind a switch that is off. Turn it on for one team first, then for everyone a week later.

## Approval

A second engineer approves every production release. The release manager can approve an urgent one alone and explains it the next day.
