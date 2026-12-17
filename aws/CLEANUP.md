# GateTime teardown

Account `801356803040`, region `ap-southeast-2`, profile `gatetime`.

Run in this order; later steps depend on earlier ones being gone.

```powershell
aws amplify delete-app --app-id <APP_ID> --region ap-southeast-2 --profile gatetime
aws apigatewayv2 delete-api --api-id <API_ID> --region ap-southeast-2 --profile gatetime
aws lambda delete-function --function-name gatetime-api --region ap-southeast-2 --profile gatetime
aws dynamodb delete-table --table-name gatetime-cache --region ap-southeast-2 --profile gatetime
aws s3 rm s3://gatetime-artefacts-801356803040 --recursive --profile gatetime
aws s3api delete-bucket --bucket gatetime-artefacts-801356803040 --region ap-southeast-2 --profile gatetime
aws logs delete-log-group --log-group-name /aws/lambda/gatetime-api --region ap-southeast-2 --profile gatetime
```

Then confirm nothing is left:

```powershell
aws resourcegroupstaggingapi get-resources --tag-filters Key=Project,Value=GateTime --region ap-southeast-2 --profile gatetime
```

Budgets are free and are deliberately NOT torn down with the app. Remove them
only when you are finished with the account:

```powershell
aws budgets delete-budget --account-id 801356803040 --budget-name GateTime-ZeroSpend-NetCharges --profile gatetime
```

**Every resource must carry `Project=GateTime`** so the tag query above is a
reliable completeness check. A resource created without that tag will not show
up and will be missed.
