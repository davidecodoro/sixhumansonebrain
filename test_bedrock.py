import boto3
import json

session = boto3.Session(profile_name="bootcamp")
bedrock = session.client("bedrock-runtime", region_name="us-east-1")

response = bedrock.invoke_model(
    modelId="us.anthropic.claude-sonnet-4-20250514-v1:0",
    body=json.dumps({
        "anthropic_version": "bedrock-2023-05-31",
        "max_tokens": 100,
        "messages": [{"role": "user", "content": "Ciao, funziona?"}]
    })
)

result = json.loads(response["body"].read())
print(result["content"][0]["text"])