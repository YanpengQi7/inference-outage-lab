import json
from transformers import PreTrainedTokenizerFast
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace
v={f"w{i}":i for i in range(256)};v["<s>"]=256;v["</s>"]=257;v["<unk>"]=258;v["user"]=259
t=Tokenizer(WordLevel(v,unk_token="<unk>"));t.pre_tokenizer=Whitespace()
f=PreTrainedTokenizerFast(tokenizer_object=t,bos_token="<s>",eos_token="</s>",unk_token="<unk>",model_max_length=2048)
f.chat_template="{% for m in messages %}{{ m['role'] }} {{ m['content'] }} {% endfor %}"
f.save_pretrained("/m")
json.dump({"architectures":["LlamaForCausalLM"],"model_type":"llama","hidden_size":256,"intermediate_size":512,"num_hidden_layers":2,"num_attention_heads":4,"num_key_value_heads":4,"vocab_size":260,"max_position_embeddings":2048,"rms_norm_eps":1e-5,"rope_theta":10000.0,"hidden_act":"silu","bos_token_id":256,"eos_token_id":257,"tie_word_embeddings":False,"torch_dtype":"float32"},open("/m/config.json","w"))
