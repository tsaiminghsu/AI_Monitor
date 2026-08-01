function Initialize()
    UpdateVariables()
end

function Update()
    UpdateVariables()
    return 1
end

function UpdateVariables()
    local f = io.open("D:\\AI_Monitor\\ai_quota_status.inc", "r")
    if not f then
        return
    end

    local values = {}

    for line in f:lines() do
        local key, val = string.match(line, "^([^=\r\n]+)=(.*)")
        if key and val then
            key = key:match("^%s*(.-)%s*$")
            SKIN:Bang('!SetVariable', key, val)
            values[key] = val
        end
    end
    f:close()

    UpdateBarMeasures(values)

    local ocStatus = tostring(SKIN:GetVariable('OpenCodeStatus') or '')
    if ocStatus == '' or ocStatus == 'Unknown' or ocStatus == 'N/A' then
        SKIN:Bang('!HideMeterGroup', 'OpenCodeSection')
    else
        SKIN:Bang('!ShowMeterGroup', 'OpenCodeSection')
    end

    SKIN:Bang('!UpdateMeter', '*')
    SKIN:Bang('!Redraw')
end

function UpdateBarMeasures(values)
    local measureMap = {
        Claude5H     = 'MeasureClaude5H',
        ClaudeWk     = 'MeasureClaudeWk',
        Codex5H      = 'MeasureCodex5H',
        CodexWk      = 'MeasureCodexWk',
        OpenCode5H   = 'MeasureOpenCode5H',
        OpenCodeWk   = 'MeasureOpenCodeWk',
        OpenCodeMo   = 'MeasureOpenCodeMo',
    }

    for varKey, measureName in pairs(measureMap) do
        local remaining = tonumber(values[varKey])
        if remaining then
            if remaining < 0 then remaining = 0 end
            if remaining > 100 then remaining = 100 end
            SKIN:Bang('!SetOption', measureName, 'Formula', tostring(remaining))
            SKIN:Bang('!UpdateMeasure', measureName)
        end
    end
end