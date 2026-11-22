$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
$language = switch -Regex ($request.language) {
    '^(zh|cmn)(-|$)' { 'zh-CN'; break }
    '^en$'          { 'en-US'; break }
    default        { $request.language }
}
$culture = [Globalization.CultureInfo]::GetCultureInfo($language)

if ($request.operation -eq 'speak') {
    $synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
    $stream = [IO.MemoryStream]::new()
    try {
        $voice = $synth.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Name -eq $request.voice } |
            Select-Object -First 1
        if ($voice) {
            $synth.SelectVoice($voice.VoiceInfo.Name)
        } else {
            $synth.SelectVoiceByHints('NotSet', 'NotSet', 0, $culture)
        }
        $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new([int]$request.sample_rate, 'Sixteen', 'Mono')
        $synth.Rate = [Math]::Max(-10, [Math]::Min(10, [int](10 * ($request.speed - 1.0))))
        $synth.SetOutputToAudioStream($stream, $format)
        $synth.Speak($request.text)
        $pcm = $stream.ToArray()
        [Console]::OpenStandardOutput().Write($pcm, 0, $pcm.Length)
    } finally {
        $synth.Dispose()
        $stream.Dispose()
    }
} elseif ($request.operation -eq 'recognize') {
    $recognizer = [System.Speech.Recognition.SpeechRecognitionEngine]::new($culture)
    $stream = [IO.MemoryStream]::new([Convert]::FromBase64String($request.wav))
    try {
        $recognizer.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
        $recognizer.SetInputToWaveStream($stream)
        $phrases = [Collections.Generic.List[string]]::new()
        do {
            $result = $recognizer.Recognize([TimeSpan]::FromSeconds(3))
            if ($result) { $phrases.Add($result.Text) }
        } while ($result -and $stream.Position -lt $stream.Length)
        $joiner = if ($culture.TwoLetterISOLanguageName -eq 'zh') { '，' } else { ' ' }
        $text = [Text.Encoding]::UTF8.GetBytes([string]::Join($joiner, $phrases))
        [Console]::OpenStandardOutput().Write($text, 0, $text.Length)
    } finally {
        $recognizer.Dispose()
        $stream.Dispose()
    }
}
