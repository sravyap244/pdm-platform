# Start / stop the AWS build, phase by phase.  Run from the project folder in PowerShell:
#   .\aws_live\session.ps1 foundation     once: the cheap, permanent layer (VPC, KMS, buckets, secrets, catalog)
#   .\aws_live\session.ps1 up 3           create that phase's resources
#   .\aws_live\session.ps1 down 3         destroy them (ALWAYS for phases 1 and 2 at the end of a session)
#   .\aws_live\session.ps1 status         what is running right now that costs money
param([Parameter(Mandatory = $true)][string]$Action, [string]$Phase = "")
$ErrorActionPreference = "Stop"
$env:AWS_PROFILE = "pdm"
$Region = "ap-south-1"
$Root = Split-Path -Parent $PSScriptRoot
$Acct = (aws sts get-caller-identity --query Account --output text).Trim()
$Layers = @{ "foundation" = "01-foundation"; "1" = "01-stream"; "2" = "02-lake"; "3" = "03-sap"; "4" = "04-ml"; "5" = "05-serve"; "6" = "06-ops"; "8" = "08-cicd" }

function Init-Layer($name) {
    $dir = Join-Path $Root "infra\live\$name"
    terraform "-chdir=$dir" init -input=false -reconfigure `
        "-backend-config=bucket=pdm-tfstate-$Acct" "-backend-config=key=$name/terraform.tfstate" `
        "-backend-config=region=$Region" "-backend-config=use_lockfile=true" "-backend-config=profile=pdm" | Out-Host
    return $dir
}

switch ($Action) {
    "foundation" { $d = Init-Layer $Layers["foundation"]; terraform "-chdir=$d" apply -auto-approve }
    "up"         { if (-not $Layers[$Phase]) { throw "unknown phase '$Phase'" }; $d = Init-Layer $Layers[$Phase]; terraform "-chdir=$d" apply -auto-approve }
    "down"       { if (-not $Layers[$Phase]) { throw "unknown phase '$Phase'" }; $d = Init-Layer $Layers[$Phase]; terraform "-chdir=$d" destroy -auto-approve }
    "status" {
        Write-Host "MSK clusters:";   aws kafka list-clusters-v2 --region $Region --query "ClusterInfoList[].[ClusterName,State]" --output table
        Write-Host "NAT gateways:";   aws ec2 describe-nat-gateways --region $Region --filter Name=state,Values=available --query "NatGateways[].NatGatewayId" --output table
        Write-Host "Redis:";          aws elasticache describe-cache-clusters --region $Region --query "CacheClusters[].[CacheClusterId,CacheClusterStatus]" --output table
        Write-Host "EMR Serverless:"; aws emr-serverless list-applications --region $Region --query "applications[].[name,state]" --output table
        Write-Host "(anything listed above costs money per hour: run 'down' for its phase. Phase 3 is free when idle.)"
    }
    default { throw "use: foundation | up <phase> | down <phase> | status" }
}
